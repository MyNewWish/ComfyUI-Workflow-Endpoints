// The Test tab: runs an endpoint through the public API, as any other program would.

import { callApi } from "./api.js";
import { fileInput, readFiles, rememberResults } from "./file_input.js";
import { readValue, valueInput } from "./value_input.js";

const $ = (id) => document.getElementById(id);

const STATUSES = { queued: "Waiting in ComfyUI's queue", running: "Running", succeeded: "Done", failed: "Failed", cancelled: "Cancelled" };
const UNFINISHED = ["queued", "running"];

let shown; // the endpoint in the form
let job; // the job on the page
let seedName; // of the job, because the endpoint may be edited while it runs
let outOfDate; // whether the page shows something other than the status of the job
let polling;

/** Shows the form of an endpoint, or of the first one. */
export async function showTest(name) {
  let templates;
  try {
    ({ templates } = await callApi("templates"));
  } catch (error) {
    return say(`Endpoints could not be loaded. ${error.message}`);
  }
  const endpoint = templates.find((template) => template.name === (name ?? shown?.name)) ?? templates[0];
  $("test-form").hidden = !endpoint;
  if (!endpoint) return say("Nothing is exposed yet. Expose a template first.");
  say(name && endpoint.name !== name ? `There is no endpoint named ${name}.` : "");
  $("test-endpoint").replaceChildren(
    ...templates.map((template) => new Option(template.name, template.name, false, template === endpoint)),
  );
  // Leaves what the user typed alone, unless the endpoint has changed.
  if (JSON.stringify(endpoint) === JSON.stringify(shown)) return;
  if (endpoint.name !== shown?.name) forgetJob();
  shown = endpoint;
  $("test-task").textContent = endpoint.task;
  $("test-fields").replaceChildren(
    ...endpoint.parameters.map((parameter) => fieldRow(parameter, parameter.name)),
    ...endpoint.extra.map((parameter) => fieldRow(parameter, `extra.${parameter.name}`)),
  );
}

function say(text) {
  $("test-message").textContent = text;
  $("test-message").hidden = !text;
}

function fieldRow(parameter, path) {
  const row = $("field").content.firstElementChild.cloneNode(true);
  row.dataset.param = path;
  row.parameter = parameter;
  row.field = parameter.type === "file" ? fileInput(parameter) : valueInput(parameter, parameter.default);
  if (parameter.kind === "seed") {
    row.field.required = false;
    row.field.value = "";
    row.field.placeholder = "Random";
  }
  row.field.id = `field-${path}`;
  row.field.setAttribute("aria-describedby", `${row.field.id}-error`);
  row.querySelector("label").htmlFor = row.field.id;
  row.querySelector("label").textContent = path;
  row.querySelector(".error").id = `${row.field.id}-error`;
  row.querySelector("label").after(row.field);
  row.querySelector(".hint").textContent = parameter.type === "file" ? fileHint(parameter) : limitsHint(parameter);
  return row;
}

function fileHint({ minimum, maximum }) {
  if (maximum === 1) return minimum ? "Needed" : "Optional";
  return minimum ? `At least ${minimum} of ${maximum}` : `Optional, up to ${maximum}`;
}

function limitsHint({ minimum, maximum, step }) {
  const limits = [minimum != null && `at least ${minimum}`, maximum != null && `at most ${maximum}`, step && `a multiple of ${step}`].filter(Boolean);
  return limits.join(", ");
}

async function readForm() {
  const values = {};
  for (const row of $("test-fields").children) {
    const isFile = row.parameter.type === "file";
    const value = isFile ? await readFiles(row.field, row.parameter) : readValue(row.field);
    if (value === null) continue; // left out, so the default or a random seed is used
    if (row.parameter.kind) values[row.parameter.name] = value;
    else (values.extra ??= {})[row.parameter.name] = value;
  }
  return values;
}

function showErrors(error) {
  let found = false;
  for (const row of $("test-fields").children) {
    const isThis = Boolean(error) && row.dataset.param === error.param;
    row.querySelector(".error").textContent = isThis ? error.message : "";
    row.field.setAttribute("aria-invalid", isThis);
    if (isThis) (row.field.querySelector("input") ?? row.field).focus();
    found ||= isThis;
  }
  say(error && !found ? error.message : "");
}

$("test-form").noValidate = true; // the API checks the values, and its answer is shown at the field
$("test-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  showErrors(null);
  const unreadable = [...$("test-fields").children].find((row) => row.field.validity?.badInput);
  if (unreadable) return showErrors({ param: unreadable.dataset.param, message: "This is not a number." });
  forgetJob();
  $("test-run").disabled = true;
  try {
    seedName = shown.parameters.find((parameter) => parameter.kind === "seed")?.name;
    const { name } = shown;
    const values = await readForm(); // uploads files, so the user may have moved on
    if (shown.name === name) follow(await callApi(`templates/${encodeURIComponent(name)}/jobs`, values));
  } catch (error) {
    showErrors(error);
  } finally {
    $("test-run").disabled = false;
  }
});
$("test-endpoint").addEventListener("change", () => (location.hash = `test/${encodeURIComponent($("test-endpoint").value)}`));

$("job-cancel").addEventListener("click", async () => {
  const { id } = job;
  $("job-cancel").disabled = true;
  try {
    const answer = await callApi(`jobs/${id}/cancel`, {});
    if (job?.id === id) follow(answer);
  } catch (error) {
    say(error.message);
    $("job-cancel").disabled = false;
  }
});

function forgetJob() {
  clearTimeout(polling);
  job = undefined;
  $("job").hidden = true;
}

function follow(latest) {
  clearTimeout(polling);
  if (latest.id !== job?.id) $("job-cancel").disabled = false;
  const news = latest.id !== job?.id || latest.status !== job.status || outOfDate;
  job = latest;
  if (news) showJob();
  if (UNFINISHED.includes(job.status)) polling = setTimeout(() => poll(job.id), 1000);
}

async function poll(id) {
  try {
    const latest = await callApi(`jobs/${id}`);
    if (job?.id === id) follow(latest);
  } catch (error) {
    if (job?.id !== id) return;
    outOfDate = true;
    $("job-status").textContent = `The status can't be read. ${error.message}`;
    polling = setTimeout(() => poll(id), 3000);
  }
}

function showJob() {
  if (job.status === "succeeded") rememberResults(job);
  outOfDate = false;
  $("job").hidden = false;
  $("job-status").textContent = job.error ? `Failed. ${job.error.message}` : STATUSES[job.status];
  $("job-status").classList.toggle("error", job.status === "failed");
  $("job-cancel").hidden = !UNFINISHED.includes(job.status);
  const details = [];
  if (seedName) details.push(`Seed ${job.parameters[seedName]}`);
  if (job.run_seconds != null) details.push(`${job.run_seconds.toFixed(1)} seconds`);
  $("job-details").textContent = details.join(", ");
  const nothing = job.status === "succeeded" && !job.outputs.length && !job.texts.length;
  $("job-results").replaceChildren(...job.outputs.map(result), ...job.texts.map(text), ...(nothing ? [text("No results.")] : []));
}

function result(output) {
  // Relative, so it works when a proxy adds a path in front.
  const url = output.url.slice(output.url.indexOf("v1/"));
  const figure = document.createElement("figure");
  const kind = output.content_type.split("/")[0];
  if (kind === "image") {
    const image = new Image();
    image.src = url;
    image.alt = output.filename;
    figure.append(image);
  } else if (kind === "video" || kind === "audio") {
    const player = document.createElement(kind);
    player.controls = true;
    player.src = url;
    figure.append(player);
  }
  const link = document.createElement("a");
  link.href = url;
  link.download = output.filename;
  link.textContent = `Download ${output.filename}`;
  figure.append(link);
  return figure;
}

function text(content) {
  const block = document.createElement("pre");
  block.textContent = content;
  return block;
}
