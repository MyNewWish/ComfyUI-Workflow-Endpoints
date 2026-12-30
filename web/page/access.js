// The API key: signing in, and setting, changing or removing it.

import { request, send, whenKeyIsNeeded } from "./api.js";

const $ = (id) => document.getElementById(id);

const OPEN = "No API key is set, so anyone who can reach ComfyUI can use this page and the API.";
const LOCKED = "An API key protects this page and the API.";
const LIMIT = "It never protects ComfyUI's own routes, such as /prompt.";

let signingIn; // shared, so that several refused calls ask only once

whenKeyIsNeeded(() => {
  signingIn ??= new Promise((resolve) => {
    $("login-error").textContent = "";
    $("login").showModal();
    $("login").querySelector("form").onsubmit = async (event) => {
      event.preventDefault();
      try {
        await send("login", { key: $("login-key").value });
      } catch (error) {
        $("login-error").textContent = error.message;
        $("login-key").select();
        return;
      }
      $("login-key").value = "";
      signingIn = undefined;
      $("login").close();
      resolve();
    };
  });
  return signingIn;
});
// The page needs the key, and a browser may close the dialog on Escape in spite of preventDefault.
$("login").addEventListener("cancel", (event) => event.preventDefault());
$("login").addEventListener("close", () => signingIn && $("login").showModal());

export async function showAccess() {
  const { set } = await request("key");
  show(set);
}

function show(set) {
  $("access-text").textContent = `${set ? LOCKED : OPEN} ${set ? LIMIT : "A key would not protect ComfyUI's own routes, such as /prompt."}`;
  $("access-change").textContent = set ? "Change API key" : "Set API key";
  $("key-title").textContent = set ? "Change the API key" : "Set an API key";
  $("key-remove").hidden = !set;
  $("access").hidden = false;
}

$("access-change").addEventListener("click", () => {
  $("key-error").textContent = "";
  $("new-key").value = "";
  $("key").showModal();
});
$("key-cancel").addEventListener("click", () => $("key").close());
$("key-remove").addEventListener("click", () => change(null));
$("key").querySelector("form").addEventListener("submit", (event) => {
  event.preventDefault();
  change($("new-key").value);
});

async function change(key) {
  try {
    const { set } = await request("key", { key }, "PUT");
    $("new-key").value = "";
    $("key").close();
    show(set);
  } catch (error) {
    $("key-error").textContent = error.message;
  }
}
