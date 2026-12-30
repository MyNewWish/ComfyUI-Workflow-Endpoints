// The Hugging Face token: where it comes from, whether it works, and pasting another.

import { request } from "./api.js";

const $ = (id) => document.getElementById(id);

const SOURCES = { environment: "the token from HF_TOKEN", page: "the token pasted here" };

let onChange = () => {};

/** Shows the token's state, and calls back whenever another token is used. */
export async function showToken(callback) {
  onChange = callback;
  try {
    show(await request("token"));
  } catch (error) {
    $("token-text").textContent = `Hugging Face: the token could not be checked. ${error.message}`;
    $("token-change").textContent = "Paste a token";
    $("token").hidden = false;
  }
}

function show(token) {
  $("token-text").textContent = `Hugging Face: ${describe(token)}`;
  $("token-text").classList.toggle("error", token.state === "rejected");
  $("token-change").textContent = token.source === "page" ? "Change or remove" : token.source ? "Use another token" : "Paste a token";
  $("token-remove").hidden = token.source !== "page";
  $("token").hidden = false;
}

function describe({ source, in_environment, state, account }) {
  if (!source) return "no token found. Only models behind a licence need one.";
  const overrides = source === "page" && in_environment ? " It overrides HF_TOKEN." : "";
  if (state === "rejected") return `${SOURCES[source]} is not accepted. It may have expired.`;
  if (state === "unknown") return `using ${SOURCES[source]}, which could not be checked just now.${overrides}`;
  return `using ${SOURCES[source]}${account ? `, of the account ${account}` : ""}.${overrides}`;
}

const isLocal = ["localhost", "127.0.0.1", "[::1]"].includes(location.hostname);
$("token-insecure").hidden = isLocal || location.protocol === "https:";

$("token-change").addEventListener("click", () => {
  $("token-error").textContent = "";
  $("new-token").value = "";
  $("token-dialog").showModal();
});
$("token-cancel").addEventListener("click", () => $("token-dialog").close());
$("token-dialog").addEventListener("close", () => ($("new-token").value = ""));
$("token-remove").addEventListener("click", () => change(null));
$("token-dialog").querySelector("form").addEventListener("submit", (event) => {
  event.preventDefault();
  change($("new-token").value);
});

async function change(token) {
  try {
    show(await request("token", { token }, "PUT"));
    $("token-dialog").close();
    onChange();
  } catch (error) {
    $("token-error").textContent = error.message;
  }
}
