// The Exposed tab: the endpoints and what can be done with them.

import { button } from "./button.js";
import { request } from "./api.js";
import { edit, update } from "./expose.js";

const $ = (id) => document.getElementById(id);

const NOTES = {
  update_available: "Update available. The template has changed. This endpoint keeps running the old version until you update it.",
  gone: "This template is no longer available. The endpoint still works.",
};

export async function showExposed() {
  try {
    const { endpoints } = await request("endpoints");
    $("endpoints").replaceChildren(...endpoints.map(endpointItem));
    say(endpoints.length ? "" : "Nothing is exposed yet. Expose a template that is ready to use.");
  } catch (error) {
    $("endpoints").replaceChildren();
    say(`Endpoints could not be loaded. ${error.message}`);
  }
}

function say(text) {
  $("exposed-message").textContent = text;
  $("exposed-message").hidden = !text;
}

function endpointItem(endpoint) {
  const item = $("endpoint").content.cloneNode(true);
  const { task } = endpoint.mapping;
  const names = endpoint.mapping.parameters.filter((parameter) => !parameter.hidden).map((parameter) => parameter.name);
  item.querySelector("h2").textContent = endpoint.name;
  item.querySelector(".meta").textContent = endpoint.default ? `${task}, default for this task` : task;
  item.querySelector(".parameters").textContent = names.length ? `Parameters: ${names.join(", ")}` : "No parameters";
  item.querySelector(".note").textContent = NOTES[endpoint.template_state] ?? "";
  item.querySelector(".note").dataset.state = endpoint.template_state;
  const test = document.createElement("a");
  test.href = `#test/${encodeURIComponent(endpoint.name)}`;
  test.textContent = "Test";
  item.querySelector(".actions").append(
    ...(endpoint.template_state === "update_available" ? [button("Update", () => update(endpoint, showExposed), "primary")] : []),
    test,
    button("Edit", () => edit(endpoint, showExposed)),
    button(endpoint.default ? "Clear default" : "Make default", () => setDefault(task, endpoint.default ? null : endpoint.name)),
    button("Remove", () => askToRemove(endpoint)),
  );
  return item;
}

async function setDefault(task, endpoint) {
  try {
    await request(`tasks/${task}/default`, { endpoint }, "PUT");
    await showExposed();
  } catch (error) {
    say(`The default could not be changed. ${error.message}`);
  }
}

let removing;

function askToRemove(endpoint) {
  removing = endpoint;
  $("remove-title").textContent = `Remove ${endpoint.name}?`;
  $("remove-default").hidden = !endpoint.default;
  $("remove-default").textContent = `It is the default for ${endpoint.mapping.task}, which will have none.`;
  $("remove-error").textContent = "";
  $("remove").showModal();
}

$("remove-cancel").addEventListener("click", () => $("remove").close());
$("remove").querySelector("form").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("remove-confirm").disabled = true;
  try {
    await request(`endpoints/${encodeURIComponent(removing.name)}`, undefined, "DELETE");
    $("remove").close();
    await showExposed();
  } catch (error) {
    $("remove-error").textContent = error.message;
  } finally {
    $("remove-confirm").disabled = false;
  }
});
