// Turns an editor workflow into the graph ComfyUI runs, using ComfyUI's own
// frontend in a hidden frame. Only this module and isolate.js, which runs inside
// the frame, depend on the frontend's internals.

const START_TIMEOUT = 60_000;
const CONVERT_TIMEOUT = 30_000;

let frame;
let last = Promise.resolve();

/** One at a time, because all conversions share one editor. */
export function convert(workflow) {
  const result = last.then(() => convertNow(workflow));
  last = result.catch(() => {});
  return result;
}

async function convertNow(workflow) {
  frame ??= start();
  let comfy;
  try {
    comfy = await frame;
  } catch (error) {
    frame = undefined; // let the next attempt start again
    throw error;
  }
  try {
    return await convertIn(comfy, workflow);
  } catch (error) {
    // It may still be loading this workflow, which must not end up in the next one.
    comfy.frameElement?.remove();
    frame = undefined;
    throw error;
  }
}

async function convertIn(comfy, workflow) {
  // ComfyUI may still be opening its default workflow, which would replace ours.
  for (let attempt = 0; attempt < 3; attempt++) {
    await within(CONVERT_TIMEOUT, comfy.app.loadGraphData(structuredClone(workflow), true, false));
    const { output } = await within(CONVERT_TIMEOUT, comfy.app.graphToPrompt());
    if (holds(comfy.app.rootGraph, workflow)) return JSON.parse(JSON.stringify(output));
    await sleep(500);
  }
  throw new Error("ComfyUI's editor did not keep the template open.");
}

function holds(graph, workflow) {
  return workflow.nodes.every((node) => graph.getNodeById(node.id)?.type === node.type);
}

async function start() {
  const element = document.createElement("iframe");
  element.src = "converter";
  element.title = "ComfyUI converter";
  element.inert = true;
  element.style.cssText = "position:fixed;left:-10000px;top:0;width:1200px;height:800px;border:0";
  document.body.append(element);
  const deadline = Date.now() + START_TIMEOUT;
  while (Date.now() < deadline) {
    const comfy = element.contentWindow;
    const started =
      comfy.app?.rootGraph &&
      Object.keys(comfy.LiteGraph?.registered_node_types ?? {}).length > 100 &&
      !comfy.document.getElementById("splash-loader");
    if (started) return comfy;
    await sleep(100);
  }
  element.remove();
  throw new Error("ComfyUI's editor did not start in time.");
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function within(ms, promise) {
  return Promise.race([
    promise,
    sleep(ms).then(() => {
      throw new Error("ComfyUI's editor took too long to convert the template.");
    }),
  ]);
}
