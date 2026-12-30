import { showAccess } from "./access.js";
import { request } from "./api.js";
import { button } from "./button.js";
import { download, watchDownloads } from "./downloads.js";
import { expose } from "./expose.js";
import { showExposed } from "./exposed.js";
import { describeMachine, showFit } from "./fit.js";
import { formatSize } from "./format.js";
import { showTest } from "./test.js";
import { showToken } from "./token.js";

const $ = (id) => document.getElementById(id);

const STATES = {
  ready: "Ready",
  partly_installed: "Partly installed",
  not_installed: "Not installed",
  nodes_missing: "Needs another ComfyUI version",
};

const SOURCES = { library: "ComfyUI library", predefined: "Predefined" };

let latest = 0;

async function loadTemplates({ keepMessage = false } = {}) {
  const mine = ++latest;
  const query = new URLSearchParams();
  if ($("search").value.trim()) query.set("search", $("search").value.trim());
  for (const id of ["category", "source", "state"]) if ($(id).value) query.set(id, $(id).value);
  try {
    const body = await request(`templates?${query}`);
    if (mine !== latest) return; // a newer search has started
    showCategories(body.categories);
    showTemplates(body.templates, keepMessage);
  } catch (error) {
    if (mine !== latest) return;
    $("templates").replaceChildren();
    $("count").textContent = "";
    showMessage(`Templates could not be loaded. ${error.message}`);
  }
}

function showMessage(text) {
  $("message").textContent = text;
  $("message").hidden = !text;
}

function showCategories(categories) {
  const select = $("category");
  const selected = select.value;
  select.replaceChildren(select.options[0], ...categories.map((name) => new Option(name, name)));
  select.value = categories.includes(selected) ? selected : "";
}

function showTemplates(templates, keepMessage) {
  $("count").textContent = templates.length === 1 ? "1 template" : `${templates.length} templates`;
  $("machine").textContent = templates.length ? describeMachine(templates[0].fit.machine) : "";
  if (!keepMessage || !templates.length) showMessage(templates.length ? "" : "No templates match. Try another search, category, source or status.");
  $("templates").replaceChildren(...templates.map(card));
}

function card(template) {
  const item = $("card").content.cloneNode(true);
  const set = (selector, text) => (item.querySelector(selector).textContent = text);
  set("h2", template.title);
  item.querySelector("h2").title = template.name;
  set(".source", SOURCES[template.source]);
  set(".category", template.category);
  set(".size", totalSize(template.fit.total_bytes ?? template.size_bytes));
  set(".description", template.description);
  const state = template.missing_nodes.length ? "nodes_missing" : template.state;
  set(".state", STATES[state]);
  item.querySelector(".state").dataset.state = state;
  if (template.thumbnail) {
    const image = new Image();
    image.src = `..${template.thumbnail}`; // relative, so it works behind a proxy path
    image.alt = "";
    image.loading = "lazy";
    item.querySelector(".thumb").append(image);
  }
  showFit(item.querySelector(".fit"), template.fit);
  showModels(item.querySelector(".models"), template.models);
  showOrigin(item.querySelector(".origin"), template.origin);
  item.querySelector(".actions").append(...actions(template));
  return item;
}

function actions(template) {
  const { fit } = template;
  const found = [];
  if (template.exposed) {
    const link = document.createElement("a");
    link.href = "#exposed";
    link.textContent = "Exposed";
    found.push(link);
  }
  if (template.missing_nodes.length) {
    const nodes = template.missing_nodes.join(", ");
    return [...found, note(`Your ComfyUI doesn't have the nodes this template needs: ${nodes}. Updating ComfyUI may add them.`)];
  }
  const isReady = template.state === "ready";
  if (fit.level === "blocked" && !fit.overridden) return [...found, button("Use anyway", () => allow(template, true))];
  if (isReady && !template.exposed) {
    found.push(
      button("Expose", () =>
        expose(template, () => {
          location.hash = "exposed";
        }),
      ),
    );
  } else if (!isReady && template.models.some((model) => model.problem)) {
    found.push(note("Some models can't be downloaded here. Open the model list to see why."));
  } else if (!isReady) {
    if (template.licence_pages.length) found.push(licenceNote(template.licence_pages));
    found.push(button("Download models", () => startDownload(template)));
  }
  if (fit.level === "blocked") found.push(button("Block again", () => allow(template, false)));
  return found;
}

function note(text) {
  const element = document.createElement("p");
  element.className = "hint";
  element.textContent = text;
  return element;
}

function licenceNote(pages) {
  const element = note("Accept the licence on Hugging Face first, with the account of your token: ");
  pages.forEach((page, index) => {
    const link = document.createElement("a");
    link.href = page;
    link.target = "_blank";
    link.rel = "noopener";
    link.textContent = new URL(page).pathname.slice(1);
    element.append(index ? ", " : "", link);
  });
  return element;
}

async function startDownload(template) {
  try {
    await download(template);
    showMessage("");
  } catch (error) {
    showMessage(`The download could not start. ${error.message}`);
    loadTemplates({ keepMessage: true }); // the reason may be a size that wasn't known yet
  }
}

async function allow(template, allowed) {
  try {
    await request(`templates/${encodeURIComponent(template.name)}/override`, { allowed }, "PUT");
    loadTemplates();
  } catch (error) {
    showMessage(`This could not be changed. ${error.message}`);
  }
}

/** Asks Hugging Face for the sizes of missing models, and which need a licence. Takes a while the first time. */
async function lookUpSizes({ tokenChanged = false } = {}) {
  try {
    const { found, locked } = await request("sizes", undefined, "POST");
    if ((found || locked || tokenChanged) && !$("templates-tab").hidden) loadTemplates({ keepMessage: true });
  } catch {
    // The sizes stay unknown, which the cards show.
  }
}

function showTab() {
  const [name, detail] = location.hash.slice(1).split("/");
  const tab = ["exposed", "test"].includes(name) ? name : "templates";
  for (const section of ["templates", "exposed", "test"]) $(`${section}-tab`).hidden = section !== tab;
  for (const link of document.querySelectorAll("nav a")) {
    if (link.hash === `#${tab}`) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  if (tab === "exposed") return showExposed();
  if (tab === "test") return showTest(detail && decodeURIComponent(detail));
  return loadTemplates();
}

function showModels(details, models) {
  if (!models.length) return details.remove();
  const installed = models.filter((model) => model.installed).length;
  details.querySelector("summary").textContent = `${installed} of ${models.length} models installed`;
  details.querySelector("ul").append(
    ...models.map((model) => {
      const item = document.createElement("li");
      const moved = model.installed && model.found_as !== model.name ? ` (found as ${model.found_as})` : "";
      const problem = model.problem ? `. ${model.problem}` : "";
      item.textContent = `${model.installed ? "Installed" : "Missing"}: ${model.directory}/${model.name}${moved}${problem}`;
      return item;
    }),
  );
}

function showOrigin(details, origin) {
  if (!origin) return details.remove();
  const lines = [`Workflow from ${origin.project}, ${origin.licence}`, ...origin.credits];
  details.querySelector("ul").append(
    ...lines.map((text) => {
      const item = document.createElement("li");
      item.textContent = text;
      return item;
    }),
  );
}

function totalSize(bytes) {
  if (bytes === null) return "Size unknown";
  return bytes ? formatSize(bytes) : "No models needed";
}

let typing;
$("search").addEventListener("input", () => {
  clearTimeout(typing);
  typing = setTimeout(() => loadTemplates(), 200);
});
for (const id of ["category", "source", "state"]) $(id).addEventListener("change", () => loadTemplates());
$("filters").addEventListener("submit", (event) => {
  event.preventDefault();
  loadTemplates();
});
window.addEventListener("hashchange", showTab);
showTab();
watchDownloads(() => loadTemplates());
lookUpSizes();
showAccess();
showToken(() => lookUpSizes({ tokenChanged: true }));
