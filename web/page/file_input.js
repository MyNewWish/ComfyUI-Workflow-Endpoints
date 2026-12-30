// Form fields for files: uploaded from this computer, or taken from an earlier result.

import { callApi } from "./api.js";

const TYPES = { image: "image/*", video: "video/*", audio: "audio/*", model: ".glb,.obj,.stl,.fbx" };
const MODEL_FILES = /\.(glb|obj|stl|fbx)$/i;
const REMEMBERED = 50;

const uploaded = new WeakMap(); // file: its ID, so that running again doesn't send it again
let results = JSON.parse(sessionStorage.getItem("results") ?? "[]"); // of this browser tab, newest first

/** Offers the results of a job as files for later ones. */
export function rememberResults(job) {
  const known = new Set(results.map((result) => `${result.job_id} ${result.output}`));
  const found = job.outputs
    .map((output, number) => ({ job_id: job.id, output: number, name: `${job.template}: ${output.filename}`, kind: kindOf(output) }))
    .filter((result) => result.kind && !known.has(`${result.job_id} ${result.output}`));
  results = [...found, ...results].slice(0, REMEMBERED);
  sessionStorage.setItem("results", JSON.stringify(results));
  for (const select of document.querySelectorAll(".earlier")) fillEarlier(select);
}

function kindOf(output) {
  if (MODEL_FILES.test(output.filename)) return "model";
  const kind = output.content_type.split("/")[0];
  return ["image", "video", "audio"].includes(kind) ? kind : null;
}

/** Makes a field for {accepts, list, maximum}, with a place for each file. */
export function fileInput({ name, accepts, maximum }) {
  const field = document.createElement("div");
  field.className = "files";
  field.setAttribute("role", "group");
  for (let number = 1; number <= maximum; number++) field.append(place(name, accepts, maximum > 1 ? number : ""));
  return field;
}

function place(name, accepts, number) {
  const row = document.createElement("div");
  const file = document.createElement("input");
  file.type = "file";
  file.accept = TYPES[accepts];
  file.setAttribute("aria-label", `${name} ${number}`.trim());
  const earlier = document.createElement("select");
  earlier.className = "earlier";
  earlier.accepts = accepts;
  earlier.setAttribute("aria-label", `Earlier result for ${name} ${number}`.trim());
  fillEarlier(earlier);
  // One or the other.
  file.addEventListener("change", () => file.files.length && (earlier.selectedIndex = 0));
  earlier.addEventListener("change", () => earlier.selectedIndex && (file.value = ""));
  row.append(...(number ? [`${number}. `] : []), file, earlier);
  return row;
}

function fillEarlier(select) {
  const chosen = select.results?.[select.selectedIndex - 1];
  select.results = results.filter((result) => result.kind === select.accepts);
  select.replaceChildren(new Option("or an earlier result"), ...select.results.map((result) => new Option(result.name)));
  select.selectedIndex = select.results.findIndex((r) => r.job_id === chosen?.job_id && r.output === chosen?.output) + 1;
  select.hidden = !select.results.length;
}

/** Uploads what is new, and returns the value for the API. Errors say which parameter they are about. */
export async function readFiles(field, { name, list }) {
  const rows = [...field.children].map((row) => ({
    file: row.querySelector("input").files[0],
    result: row.querySelector("select").results[row.querySelector("select").selectedIndex - 1],
  }));
  const isFilled = (row) => row.file || row.result;
  const count = rows.filter(isFilled).length;
  if (!rows.slice(0, count).every(isFilled)) throw problem(name, "Fill in the files in order, without gaps.");
  const values = [];
  for (const { file, result } of rows.slice(0, count)) {
    values.push(result ? { job_id: result.job_id, output: result.output } : { file_id: await upload(name, file) });
  }
  return list ? values : (values[0] ?? null);
}

async function upload(name, file) {
  if (!uploaded.has(file)) {
    const form = new FormData();
    form.append("file", file);
    try {
      uploaded.set(file, (await callApi("files", form)).id);
    } catch (error) {
      throw problem(name, `${file.name}: ${error.message}`);
    }
  }
  return uploaded.get(file);
}

function problem(param, message) {
  return Object.assign(new Error(message), { param });
}
