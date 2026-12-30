"""Convert every usable installed template in a real ComfyUI and browser.

Not part of the normal tests. Run it with ComfyUI's Python, from any folder:

    python real_checks/check_conversion.py PATH_TO_COMFYUI [--chrome PATH]

It starts its own ComfyUI on port 8199, without other custom nodes and with
temporary user, input, output and temp folders, so your own ComfyUI and its data
aren't touched. Nothing is installed or generated.

It fails if a template can't be converted, or if converting changes anything in
another ComfyUI tab with unsaved work, or if a predefined template doesn't fit
this ComfyUI. It also lists templates that ComfyUI
can't run and templates without a suggested mapping, which are not failures.
"""

import asyncio
import json
import sys

from harness import NODE, REPO, SITE, open_tab, run, show

sys.path.insert(0, str(REPO))

from workflow_endpoints.catalog import PREDEFINED_PREFIX  # noqa: E402
from workflow_endpoints.http import PREDEFINED  # noqa: E402
from workflow_endpoints.mapping import find_problems  # noqa: E402
from workflow_endpoints.suggestion import suggest  # noqa: E402

STARTED = "window.app?.rootGraph && LiteGraph.registered_node_types.CLIPTextEncode && !document.getElementById('splash-loader')"
MAKE_UNSAVED_WORK = """(() => {
  const node = LiteGraph.createNode("CLIPTextEncode");
  app.rootGraph.add(node);
  node.widgets[0].value = "UNSAVED WORK";
  app.extensionManager.workflow.activeWorkflow.changeTracker?.captureCanvasState?.();
})()"""
TAB_STATE = """(async () => ({
  graph: JSON.stringify(app.rootGraph.serialize().nodes.map((n) => [n.id, n.type, n.widgets_values])),
  // ComfyUI saves drafts again on every reload, which only changes their time.
  "local storage": JSON.stringify(Object.entries(localStorage).sort()).replace(/updatedAt\\W+\\d+/g, "updatedAt"),
  "session storage": JSON.stringify(Object.entries(sessionStorage).sort()),
  "open tabs": app.extensionManager.workflow.openWorkflows.map((w) => w.path).join(),
  settings: await (await fetch("/api/settings")).text(),
  queue: await (await fetch("/api/queue")).text(),
}))()"""
CONVERT = """(async () => {
  const { convert } = await import("./assets/converter.js");
  return await Promise.all(NAMES.map(async (name) =>
    convert(await (await fetch(`admin/templates/${name}/workflow`)).json())));
})()"""


async def check(session, work, templates, options):
    async with session.get(f"{SITE}/object_info") as response:
        definitions = await response.json()

    own = await open_tab(session, work, SITE)
    await own.wait_for(STARTED)
    await asyncio.sleep(2)
    await own.run(MAKE_UNSAVED_WORK)
    await asyncio.sleep(3)  # ComfyUI saves drafts after a short delay
    await reload(own)  # so that only conversions can explain a difference after the next one
    before = await own.run(TAB_STATE)
    if "UNSAVED WORK" not in before["local storage"]:
        raise RuntimeError("The check could not create unsaved work, so it can't tell whether it is kept.")

    page = await open_tab(session, work, f"{NODE}/")
    await page.wait_for("document.querySelector('.card')")
    failed, refused, unmapped = [], [], []
    graphs = {}
    templates = [name for name in templates if not name.startswith(PREDEFINED_PREFIX)]  # those need no conversion
    for number, name in enumerate(templates, 1):
        print(f"\r{number}/{len(templates)}", end="", flush=True)
        try:
            [graph] = await page.run(CONVERT.replace("NAMES", json.dumps([name])))
        except RuntimeError as error:
            failed.append(f"{name}: {error}")
            continue
        graphs[name] = graph
        broken = missing_inputs(graph, definitions)
        if broken:
            refused.append(f"{name}: {broken}")
        if not suggest(graph, definitions)["parameters"]:
            unmapped.append(name)
    print()

    pair = look_alikes(graphs)
    if pair and await page.run(CONVERT.replace("NAMES", json.dumps(pair))) != [graphs[name] for name in pair]:
        failed.append(f"{' and '.join(pair)}: mixed up when converted at the same time")

    after = await own.run(TAB_STATE)
    changed = [key for key in before if before[key] != after[key]]
    await reload(own)
    after = await own.run(TAB_STATE)
    changed += [f"{key} after a reload" for key in before if before[key] != after[key]]

    unfit = await unfit_predefined(session, definitions)
    show("Predefined templates that this ComfyUI can't use", unfit)
    show("Could not be converted", failed)
    show("Changed in the other tab", changed)
    show("Broken templates, which can't be exposed", refused)
    show("No parameters suggested", unmapped)
    return 1 if failed or changed or unfit else 0


async def unfit_predefined(session, definitions):
    """Nodes that aren't built in, unknown model folders, and mappings that don't fit the nodes."""
    async with session.get(f"{NODE}/admin/templates?source=predefined") as response:
        listed = {t["name"]: t for t in (await response.json())["templates"]}
    found = []
    for path in sorted(PREDEFINED.glob("*.json")):
        template = listed.get(path.stem)
        if not template:
            found.append(f"{path.stem}: left out, see ComfyUI's log")
            continue
        shipped = json.loads(path.read_text(encoding="utf-8"))
        problems = [f"no built-in node {name}" for name in template["missing_nodes"]]
        problems += [f"{m['name']}: {m['problem']}" for m in template["models"] if m["problem"]]
        if not template["missing_nodes"]:
            problems += [f"{p['param']}: {p['message']}" for p in find_problems(shipped["graph"], definitions, shipped["mapping"])]
        found += [f"{path.stem}: {problem}" for problem in problems]
    return found


async def reload(tab):
    await tab.send("Page.reload")
    await asyncio.sleep(2)
    await tab.wait_for(STARTED)
    await asyncio.sleep(3)


def look_alikes(graphs):
    """Two templates with the same nodes but different values, which are the easiest to mix up."""
    seen = {}
    for name, graph in graphs.items():
        nodes = json.dumps({node_id: node["class_type"] for node_id, node in graph.items()}, sort_keys=True)
        other = seen.setdefault(nodes, name)
        if graphs[other] != graph:
            return [other, name]
    return None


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


if __name__ == "__main__":
    run(check, __doc__)
