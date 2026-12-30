const $ = (id) => document.getElementById(id);

const STATES = {
  ready: "Models installed",
  partly_installed: "Some models missing",
  not_installed: "Models not installed",
};

let latest = 0;

async function load() {
  const request = ++latest;
  const query = new URLSearchParams();
  if ($("search").value.trim()) query.set("search", $("search").value.trim());
  if ($("category").value) query.set("category", $("category").value);
  try {
    const response = await fetch(`admin/templates?${query}`);
    const body = await response.json();
    if (request !== latest) return; // a newer search has started
    if (!response.ok) throw new Error(body.message);
    showCategories(body.categories);
    showTemplates(body.templates);
  } catch (error) {
    if (request !== latest) return;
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
  set(".size", template.size_bytes ? formatSize(template.size_bytes) : "Size unknown");
  set(".description", template.description);
  set(".state", template.models.length ? STATES[template.state] : "No models needed");
  item.querySelector(".state").dataset.state = template.state;
  if (template.thumbnail) {
    const image = new Image();
    image.src = `..${template.thumbnail}`; // relative, so it works behind a proxy path
    image.alt = "";
    image.loading = "lazy";
    item.querySelector(".thumb").append(image);
  }
  showModels(item.querySelector(".models"), template.models);
  return item;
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
  const gb = bytes / 1e9;
  return gb >= 1 ? `${gb.toFixed(1)} GB` : `${Math.max(1, Math.round(bytes / 1e6))} MB`;
}

let typing;
$("search").addEventListener("input", () => {
  clearTimeout(typing);
  typing = setTimeout(load, 200);
});
$("category").addEventListener("change", load);
$("filters").addEventListener("submit", (event) => {
  event.preventDefault();
  load();
});
load();
