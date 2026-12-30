import { request } from "./api.js";
import { expose } from "./expose.js";

const $ = (id) => document.getElementById(id);

const STATES = {
  ready: "Ready",
  partly_installed: "Partly installed",
  not_installed: "Not installed",
};

let latest = 0;

async function loadTemplates() {
  const mine = ++latest;
  const query = new URLSearchParams();
  if ($("search").value.trim()) query.set("search", $("search").value.trim());
  if ($("category").value) query.set("category", $("category").value);
  try {
    const body = await request(`templates?${query}`);
    if (mine !== latest) return; // a newer search has started
    showCategories(body.categories);
    showTemplates(body.templates);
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

function showTemplates(templates) {
  $("count").textContent = templates.length === 1 ? "1 template" : `${templates.length} templates`;
  showMessage(templates.length ? "" : "No templates match. Try another search or category.");
  $("templates").replaceChildren(...templates.map(card));
}

function card(template) {
  const item = $("card").content.cloneNode(true);
  const set = (selector, text) => (item.querySelector(selector).textContent = text);
  set("h2", template.title);
  item.querySelector("h2").title = template.name;
  set(".category", template.category);
  set(".size", formatSize(template.size_bytes));
  set(".description", template.description);
  set(".state", STATES[template.state]);
  item.querySelector(".state").dataset.state = template.state;
  if (template.thumbnail) {
    const image = new Image();
    image.src = `..${template.thumbnail}`; // relative, so it works behind a proxy path
    image.alt = "";
    image.loading = "lazy";
    item.querySelector(".thumb").append(image);
  }
  showModels(item.querySelector(".models"), template.models);
  item.querySelector(".actions").append(...actions(template));
  return item;
}

function actions(template) {
  if (template.exposed) {
    const link = document.createElement("a");
    link.href = "#exposed";
    link.textContent = "Exposed";
    return [link];
  }
  if (template.state !== "ready") return [];
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = "Expose";
  button.addEventListener("click", () =>
    expose(template, () => {
      location.hash = "exposed";
    }),
  );
  return [button];
}

async function loadEndpoints() {
  try {
    const { endpoints } = await request("endpoints");
    $("endpoints").replaceChildren(...endpoints.map(endpointItem));
    showExposedMessage(endpoints.length ? "" : "Nothing is exposed yet. Expose a template that is ready to use.");
  } catch (error) {
    $("endpoints").replaceChildren();
    showExposedMessage(`Endpoints could not be loaded. ${error.message}`);
  }
}

function showExposedMessage(text) {
  $("exposed-message").textContent = text;
  $("exposed-message").hidden = !text;
}

function endpointItem(endpoint) {
  const item = $("endpoint").content.cloneNode(true);
  const names = endpoint.mapping.parameters.map((parameter) => parameter.name);
  item.querySelector("h2").textContent = endpoint.name;
  item.querySelector(".meta").textContent = endpoint.mapping.task;
  item.querySelector(".parameters").textContent = names.length ? `Parameters: ${names.join(", ")}` : "No parameters";
  return item;
}

function showTab() {
  const exposed = location.hash === "#exposed";
  $("templates-tab").hidden = exposed;
  $("exposed-tab").hidden = !exposed;
  for (const link of document.querySelectorAll("nav a")) {
    const selected = link.hash === (exposed ? "#exposed" : "#templates");
    if (selected) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  return exposed ? loadEndpoints() : loadTemplates();
}

function showModels(details, models) {
  if (!models.length) return details.remove();
  const installed = models.filter((model) => model.installed).length;
  details.querySelector("summary").textContent = `${installed} of ${models.length} models installed`;
  details.querySelector("ul").append(
    ...models.map((model) => {
      const item = document.createElement("li");
      item.textContent = `${model.installed ? "Installed" : "Missing"}: ${model.directory}/${model.name}`;
      return item;
    }),
  );
}

function formatSize(bytes) {
  if (bytes === null) return "Size unknown";
  if (bytes === 0) return "No models needed";
  const gb = bytes / 1e9;
  return gb >= 1 ? `${gb.toFixed(1)} GB` : `${Math.max(1, Math.round(bytes / 1e6))} MB`;
}

let typing;
$("search").addEventListener("input", () => {
  clearTimeout(typing);
  typing = setTimeout(loadTemplates, 200);
});
$("category").addEventListener("change", loadTemplates);
$("filters").addEventListener("submit", (event) => {
  event.preventDefault();
  loadTemplates();
});
window.addEventListener("hashchange", showTab);
showTab();
