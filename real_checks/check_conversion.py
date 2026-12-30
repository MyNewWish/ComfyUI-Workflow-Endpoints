"""Convert every usable installed template in a real ComfyUI and browser.

Not part of the normal tests. Run it with ComfyUI's Python, from any folder:

    python real_checks/check_conversion.py PATH_TO_COMFYUI [--chrome PATH]

It starts its own ComfyUI on port 8199, without other custom nodes and with
temporary user, input, output and temp folders, so your own ComfyUI and its data
aren't touched. Nothing is installed or generated.

It fails if a template can't be converted, or if converting changes anything in
another ComfyUI tab with unsaved work. It also lists templates that ComfyUI
can't run and templates without a suggested mapping, which are not failures.
"""

import argparse
import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import aiohttp

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from workflow_endpoints.mapping import suggest  # noqa: E402

PORT = 8199
SITE = f"http://127.0.0.1:{PORT}"
CHROME = [
    "C:/Program Files/Google/Chrome/Application/chrome.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "google-chrome",
    "chromium",
]

STARTED = "window.app?.rootGraph && LiteGraph.registered_node_types.CLIPTextEncode && !document.getElementById('splash-loader')"
MAKE_UNSAVED_WORK = """(() => {
  const node = LiteGraph.createNode("CLIPTextEncode");
  app.rootGraph.add(node);
  node.widgets[0].value = "UNSAVED WORK";
  app.extensionManager.workflow.activeWorkflow.changeTracker?.captureCanvasState?.();
})()"""
TAB_STATE = """(async () => ({
  graph: JSON.stringify(app.rootGraph.serialize().nodes.map((n) => [n.id, n.type, n.widgets_values])),
  "local storage": JSON.stringify(Object.entries(localStorage).sort()),
  "session storage": JSON.stringify(Object.entries(sessionStorage).sort()),
  "open tabs": app.extensionManager.workflow.openWorkflows.map((w) => w.path).join(),
  settings: await (await fetch("/api/settings")).text(),
  queue: await (await fetch("/api/queue")).text(),
}))()"""
CONVERT = """(async () => {
  const { convert } = await import("./assets/converter.js");
  const workflow = await (await fetch(`admin/templates/${NAME}/workflow`)).json();
  return await convert(workflow);
})()"""


class Tab:
    """A browser tab, driven through the Chrome DevTools protocol."""

    def __init__(self, socket):
        self._socket = socket
        self._last_id = 0

    async def send(self, method, **params):
        self._last_id += 1
        await self._socket.send_json({"id": self._last_id, "method": method, "params": params})
        while True:
            message = await self._socket.receive_json()
            if message.get("id") == self._last_id:
                return message.get("result", {})

    async def run(self, script):
        answer = await self.send(
            "Runtime.evaluate", expression=script, awaitPromise=True, returnByValue=True, userGesture=True
        )
        if "exceptionDetails" in answer:
            details = answer["exceptionDetails"]
            raise RuntimeError(details.get("exception", {}).get("description") or details["text"])
        return answer["result"].get("value")

    async def wait_for(self, condition, seconds=90):
        for _ in range(seconds * 2):
            try:
                if await self.run(f"Boolean({condition})"):
                    return
            except RuntimeError:
                pass  # the page is still loading
            await asyncio.sleep(0.5)
        raise TimeoutError(condition)


async def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("comfyui", type=Path)
    parser.add_argument("--chrome", default=next((c for c in CHROME if shutil.which(c)), None))
    options = parser.parse_args()
    if not options.chrome:
        parser.error("Chrome was not found. Give its path with --chrome.")
    work = Path(tempfile.mkdtemp(prefix="workflow-endpoints-check-"))
    processes = []
    try:
        processes.append(start_comfyui(options.comfyui, work))
        processes.append(start_chrome(options.chrome, work))
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60)) as session:
            return await check(session, work, processes[0])
    finally:
        for process in processes:
            process.terminate()
            process.wait()
        shutil.rmtree(work, ignore_errors=True)


def start_comfyui(comfyui, work):
    nodes = work / "nodes" / "custom_nodes"
    shutil.copytree(REPO, nodes / REPO.name, ignore=shutil.ignore_patterns(".git", "__pycache__"))
    (work / "paths.yaml").write_text(json.dumps({"check": {"custom_nodes": nodes.as_posix()}}))
    arguments = [sys.executable, "main.py", "--port", PORT, "--disable-auto-launch", "--disable-all-custom-nodes"]
    arguments += ["--whitelist-custom-nodes", REPO.name, "--extra-model-paths-config", work / "paths.yaml"]
    arguments += ["--database-url", "sqlite:///:memory:"]
    for kind in ("user", "input", "output", "temp"):
        (work / kind).mkdir()
        arguments += [f"--{kind}-directory", work / kind]
    log = open(work / "comfyui.log", "w")
    environment = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    return subprocess.Popen(list(map(str, arguments)), cwd=comfyui, stdout=log, stderr=log, env=environment)


def start_chrome(chrome, work):
    arguments = [chrome, "--headless=new", "--no-first-run", "--remote-debugging-port=0", "--window-size=1400,900"]
    arguments += ["--disable-renderer-backgrounding", "--disable-background-timer-throttling"]
    return subprocess.Popen(
        [*arguments, f"--user-data-dir={work / 'chrome'}", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )


async def check(session, work, comfyui):
    templates = await wait_for_node(session, work, comfyui)
    async with session.get(f"{SITE}/object_info") as response:
        definitions = await response.json()

    own = await open_tab(session, work, SITE)
    await own.wait_for(STARTED)
    await asyncio.sleep(2)
    await own.run(MAKE_UNSAVED_WORK)
    await asyncio.sleep(3)  # ComfyUI saves drafts after a short delay
    before = await own.run(TAB_STATE)
    if "UNSAVED WORK" not in before["local storage"]:
        raise RuntimeError("The check could not create unsaved work, so it can't tell whether it is kept.")

    page = await open_tab(session, work, f"{SITE}/workflow-endpoints/")
    await page.wait_for("document.querySelector('.card')")
    failed, refused, unmapped = [], [], []
    for number, name in enumerate(templates, 1):
        print(f"\r{number}/{len(templates)}", end="", flush=True)
        try:
            graph = await page.run(CONVERT.replace("NAME", json.dumps(name)))
        except RuntimeError as error:
            failed.append(f"{name}: {error}")
            continue
        broken = missing_inputs(graph, definitions)
        if broken:
            refused.append(f"{name}: {broken}")
        if not suggest(graph, definitions)["parameters"]:
            unmapped.append(name)
    print()

    after = await own.run(TAB_STATE)
    changed = [key for key in before if before[key] != after[key]]
    await own.send("Page.reload")
    await asyncio.sleep(2)
    await own.wait_for(STARTED)
    await asyncio.sleep(2)
    if (await own.run(TAB_STATE))["graph"] != before["graph"]:
        changed.append("graph after a reload")

    show("Could not be converted", failed)
    show("Changed in the other tab", changed)
    show("Broken templates, which can't be exposed", refused)
    show("No parameters suggested", unmapped)
    return 1 if failed or changed else 0


def missing_inputs(graph, definitions):
    """Required inputs without a value, on nodes that contribute to a result.

    Missing models and sample files are normal here, so they aren't reported.
    """
    running = {n for n in graph if definitions.get(graph[n]["class_type"], {}).get("output_node")}
    waiting = list(running)
    while waiting:
        for value in graph[waiting.pop()]["inputs"].values():
            if isinstance(value, list) and value and value[0] in graph and value[0] not in running:
                running.add(value[0])
                waiting.append(value[0])
    return ", ".join(
        f"{graph[node_id]['class_type']} (node {node_id}) has no {name}"
        for node_id in running
        for name, spec in definitions.get(graph[node_id]["class_type"], {}).get("input", {}).get("required", {}).items()
        if name not in graph[node_id]["inputs"] and not str(spec[0]).startswith("COMFY_")  # may be empty
    )


async def wait_for_node(session, work, comfyui):
    for _ in range(180):
        if comfyui.poll() is not None:
            break
        try:
            async with session.get(f"{SITE}/workflow-endpoints/admin/templates") as response:
                if response.status == 200:
                    return [t["name"] for t in (await response.json())["templates"]]
        except aiohttp.ClientError:
            pass
        await asyncio.sleep(1)
    raise RuntimeError("ComfyUI did not start.\n" + (work / "comfyui.log").read_text(errors="replace")[-3000:])


async def open_tab(session, work, url):
    port = (work / "chrome" / "DevToolsActivePort").read_text().split()[0]
    async with session.put(f"http://127.0.0.1:{port}/json/new?{url}") as response:
        address = (await response.json())["webSocketDebuggerUrl"]
    return Tab(await session.ws_connect(address, max_msg_size=0, timeout=aiohttp.ClientWSTimeout(ws_receive=180)))


def show(title, items):
    print(f"\n{title}: {len(items)}")
    for item in items:
        print(f"  {item}")


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
