// The panel that shows model downloads while there are any.

import { request } from "./api.js";
import { formatSize } from "./format.js";

const STATES = { queued: "Waiting", done: "Done", cancelled: "Cancelled" };
const ACTIVE = ["queued", "downloading"];

const $ = (id) => document.getElementById(id);

let polling;
let finished = 0;
let onInstalled = () => {};

/** Calls back whenever another file has been installed. */
export function watchDownloads(callback) {
  onInstalled = callback;
  return refresh();
}

export async function download(template) {
  show((await request("downloads", { template: template.name })).downloads);
}

async function refresh() {
  try {
    show((await request("downloads")).downloads);
  } catch (error) {
    $("downloads-summary").textContent = `Progress is not available. ${error.message}`;
    schedule();
  }
}

function schedule() {
  clearTimeout(polling);
  polling = setTimeout(refresh, 1000);
}

function show(downloads) {
  clearTimeout(polling);
  const active = downloads.some((item) => ACTIVE.includes(item.state));
  const done = downloads.filter((item) => item.state === "done").length;
  $("downloads").hidden = !active && done === downloads.length;
  const counted = downloads.filter((item) => item.state !== "cancelled");
  $("downloads-summary").textContent = `${active ? "Downloading models" : "Downloads stopped"}: ${done} of ${counted.length} files done`;
  $("downloads-progress").max = counted.length || 1;
  $("downloads-progress").value = counted.reduce((sum, item) => sum + fraction(item), 0);
  updateRows(downloads);
  if (done > finished) onInstalled();
  finished = done;
  if (active) schedule();
}

function fraction(item) {
  if (item.state === "done") return 1;
  return item.total ? item.received / item.total : 0;
}

// Rows are kept between updates, so a Cancel button doesn't lose focus every second.
function updateRows(downloads) {
  const rows = new Map([...$("downloads-files").children].map((row) => [row.dataset.key, row]));
  $("downloads-files").append(
    ...downloads.flatMap((item) => {
      const key = `${item.directory}/${item.name}`;
      const row = rows.get(key);
      rows.delete(key);
      if (row) fillRow(row, item);
      return row ? [] : [fillRow(newRow(key, item), item)];
    }),
  );
  for (const row of rows.values()) row.remove();
}

function newRow(key, item) {
  const row = $("download").content.firstElementChild.cloneNode(true);
  row.dataset.key = key;
  row.querySelector(".name").textContent = key;
  const cancel = row.querySelector("button");
  cancel.setAttribute("aria-label", `Cancel ${item.name}`);
  cancel.addEventListener("click", async () => {
    const { directory, name } = item;
    // It may have finished just now, so show the current state either way.
    await request("downloads/cancel", { directory, name }).catch(() => {});
    refresh();
  });
  return row;
}

function fillRow(row, item) {
  row.querySelector("progress").value = fraction(item);
  row.querySelector(".status").textContent = status(item);
  if (item.link) {
    const link = document.createElement("a");
    link.href = item.link;
    link.target = "_blank";
    link.rel = "noopener";
    link.textContent = "Open the model's page";
    row.querySelector(".status").append(" ", link);
  }
  row.querySelector(".status").classList.toggle("error", item.state === "failed");
  row.querySelector("button").hidden = !ACTIVE.includes(item.state);
  return row;
}

function status(item) {
  if (item.state === "failed") return item.error;
  if (item.state !== "downloading") return STATES[item.state];
  if (!item.total) return "Starting";
  if (item.received === item.total) return "Checking";
  return `${formatSize(item.received)} of ${formatSize(item.total)}`;
}
