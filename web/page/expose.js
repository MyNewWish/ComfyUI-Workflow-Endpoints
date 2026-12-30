// The dialog that turns a template into an endpoint.

import { request } from "./api.js";
import { convert } from "./converter.js";

const TASKS = [
  "text-to-image",
  "image-to-image",
  "text-to-video",
  "image-to-video",
  "video-to-video",
  "text-to-audio",
  "audio-to-audio",
  "to-3d",
  "to-text",
];

const $ = (id) => document.getElementById(id);
const dialog = $("expose");

let current; // {template, graph, mapping, done} for the open dialog

export async function expose(template, done) {
  const mine = (current = { template: template.name, done });
  $("expose-title").textContent = `Expose ${template.title}`;
  $("mapping").hidden = true;
  $("confirm").disabled = true;
  say("Converting the template. This can take a few seconds.");
  dialog.showModal();
  try {
    const workflow = await request(`templates/${encodeURIComponent(template.name)}/workflow`);
    const graph = await convert(workflow);
    const { mapping } = await request("suggestions", { template: template.name, graph });
    if (current !== mine) return; // closed, or another template was opened
    Object.assign(mine, { graph, mapping });
    showMapping();
    say("Check what callers can control, then expose the template.");
  } catch (error) {
    if (current === mine) say(error.message, true);
  }
}

function say(text, isError = false) {
  $("expose-status").textContent = text;
  $("expose-status").classList.toggle("error", isError);
}

function showMapping() {
  const { graph, mapping } = current;
  $("task").replaceChildren(...TASKS.map((task) => new Option(task, task, false, task === mapping.task)));
  $("parameters").replaceChildren(...mapping.parameters.map((parameter) => parameterRow(parameter, graph)));
  $("parameters").closest("table").hidden = !mapping.parameters.length;
  $("no-parameters").hidden = mapping.parameters.length > 0;
  $("outputs").replaceChildren(
    ...mapping.outputs.map((id) => {
      const label = document.createElement("label");
      label.append(checkbox(id), ` ${nodeName(graph, id)}`);
      return label;
    }),
  );
  $("mapping").hidden = false;
  $("confirm").disabled = false;
}

function parameterRow(parameter, graph) {
  const row = document.createElement("tr");
  const box = checkbox(parameter.name);
  box.setAttribute("aria-label", `Let callers set ${parameter.name}`);
  const controls = parameter.targets.map((target) => `${nodeName(graph, target.node)}, ${target.input}`);
  for (const content of [box, parameter.name, controls.join("; "), String(parameter.default)]) {
    const cell = document.createElement("td");
    cell.append(content);
    row.append(cell);
  }
  row.lastChild.className = "default";
  return row;
}

function checkbox(value) {
  const box = document.createElement("input");
  box.type = "checkbox";
  box.value = value;
  box.checked = true;
  return box;
}

function nodeName(graph, id) {
  return `${graph[id]._meta?.title || graph[id].class_type} (node ${id})`;
}

function ticked(container) {
  return new Set([...container.querySelectorAll("input:checked")].map((box) => box.value));
}

dialog.querySelector("form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const mine = current;
  const { template, graph, mapping, done } = mine;
  const parameters = ticked($("parameters"));
  const outputs = ticked($("outputs"));
  $("confirm").disabled = true;
  try {
    await request("endpoints", {
      template,
      graph,
      mapping: {
        task: $("task").value,
        parameters: mapping.parameters.filter((parameter) => parameters.has(parameter.name)),
        outputs: mapping.outputs.filter((id) => outputs.has(id)),
      },
    });
    if (current === mine) dialog.close();
    done();
  } catch (error) {
    if (current !== mine) return;
    say(error.message, true);
    $("confirm").disabled = false;
  }
});
$("cancel").addEventListener("click", () => dialog.close());
dialog.addEventListener("close", () => (current = undefined));
