"""Runs a real ComfyUI and browser for the checks in this folder.

ComfyUI gets its own port, no other custom nodes, and temporary user, input,
output and temp folders. It uses the models of the ComfyUI it is started from.
"""

import argparse
import asyncio
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

import aiohttp

REPO = Path(__file__).resolve().parent.parent
PORT = 8199
SITE = f"http://127.0.0.1:{PORT}"
NODE = f"{SITE}/workflow-endpoints"
CHROME = [
    "C:/Program Files/Google/Chrome/Application/chrome.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "google-chrome",
    "chromium",
]


def run(check, description, add_options=lambda parser: None):
    """Reads the command line, runs check(session, work, templates, options), and exits with what it returns."""
    parser = argparse.ArgumentParser(description=description, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("comfyui", type=Path)
    parser.add_argument("--chrome", default=next((c for c in CHROME if shutil.which(c)), None))
    add_options(parser)
    options = parser.parse_args()
    if not options.chrome:
        parser.error("Chrome was not found. Give its path with --chrome.")
    with socket.socket() as probe:
        probe.settimeout(1)
        if probe.connect_ex(("127.0.0.1", PORT)) == 0:
            parser.error(f"Port {PORT} is already in use. Stop the program that uses it first.")
    sys.exit(asyncio.run(_run(check, options)))


async def _run(check, options):
    work = Path(tempfile.mkdtemp(prefix="workflow-endpoints-check-"))
    processes = []
    try:
        processes.append(start_comfyui(options.comfyui, work))
        processes.append(start_chrome(options.chrome, work))
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=360)) as session:
            templates = await wait_for_node(session, work, processes[0])
            return await check(session, work, templates, options)
    finally:
        for process in processes:
            process.terminate()
            process.wait()
        shutil.rmtree(work, ignore_errors=True)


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


async def wait_for_node(session, work, comfyui):
    for _ in range(180):
        if comfyui.poll() is not None:
            break
        try:
            async with session.get(f"{NODE}/admin/templates") as response:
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
