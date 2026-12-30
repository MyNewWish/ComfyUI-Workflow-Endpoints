// The dialog that turns a template into an endpoint, or edits or updates one.

import { request } from "./api.js";
import { convert } from "./converter.js";
import { markProblem, readMapping, showMapping } from "./mapping_editor.js";

const $ = (id) => document.getElementById(id);
const dialog = $("expose");

let current; // {save, done} for the open dialog

export function expose(template, done) {
  open(`Expose ${template.title}`, "Expose", "Preparing the template. This can take a few seconds.", done, async () => {
    const graph = await workflowOf(template);
    const answer = await request("suggestions", { template: template.name, graph });
    return { answer, save: (mapping) => request("endpoints", { template: template.name, graph, mapping }) };
  });
}

export function edit(endpoint, done) {
  const path = `endpoints/${encodeURIComponent(endpoint.name)}`;
  open(`Edit ${endpoint.name}`, "Save", "Loading.", done, async () => ({
    answer: await request(path),
    save: (mapping) => request(path, { mapping }, "PUT"),
  }));
}

/** Moves an endpoint to the installed version of its template. */
export function update(endpoint, done) {
  const path = `endpoints/${encodeURIComponent(endpoint.name)}/update`;
  open(`Update ${endpoint.name}`, "Update", "Preparing the new version. This can take a few seconds.", done, async () => {
    const graph = await workflowOf(endpoint);
    const answer = await request(`${path}/suggestion`, { graph });
    return { answer, save: (mapping) => request(path, { graph, mapping }) };
  });
}

/** The converted workflow of a library template. Others come with one, so there is nothing to send. */
async function workflowOf({ name, source }) {
  if (source !== "library") return undefined;
  return convert(await request(`templates/${encodeURIComponent(name)}/workflow`));
}

async function open(title, action, progress, done, prepare) {
  const mine = (current = { done });
  $("expose-title").textContent = title;
  $("confirm").textContent = action;
  $("mapping").hidden = true;
  $("confirm").disabled = true;
  say(progress);
  dialog.showModal();
  try {
    const { answer, save } = await prepare();
    if (current !== mine) return; // closed, or opened for something else
    mine.save = save;
    showMapping(answer);
    say("Check what callers can control. Nothing changes until you confirm.");
    $("confirm").disabled = false;
  } catch (error) {
    if (current === mine) say(error.message, true);
  }
}

function say(text, isError = false) {
  $("expose-status").textContent = text;
  $("expose-status").classList.toggle("error", isError);
}

dialog.querySelector("form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const mine = current;
  $("confirm").disabled = true;
  try {
    await mine.save(readMapping());
    if (current === mine) dialog.close();
    mine.done();
  } catch (error) {
    if (current !== mine) return;
    say(error.message, true);
    $("expose-status").scrollIntoView({ block: "nearest" });
    markProblem(error.param);
    $("confirm").disabled = false;
  }
});
$("cancel").addEventListener("click", () => dialog.close());
dialog.addEventListener("close", () => (current = undefined));
