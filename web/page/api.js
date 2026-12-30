// Calls the node's routes, and asks for the API key when one is needed.

let askForKey;

/** Sets the function that signs the page in. It resolves once that has worked. */
export function whenKeyIsNeeded(ask) {
  askForKey = ask;
}

/** Calls a management route. */
export function request(path, body, method) {
  return send(`admin/${path}`, body, method);
}

/** Calls the public API, as any other program would. */
export function callApi(path, body, method) {
  return send(`v1/${path}`, body, method);
}

/** Calls any of the node's routes, with an object or a form. Errors carry the status, and the param at fault if there is one. */
export async function send(path, body, method = body ? "POST" : "GET") {
  const options = { method };
  if (body instanceof FormData) {
    options.body = body;
  } else if (body) {
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(body);
  }
  const response = await fetch(path, options);
  const answer = await response.json().catch(() => ({}));
  if (response.ok) return answer;
  if (response.status === 401 && answer.code === "api_key_required") {
    await askForKey();
    return send(path, body, method);
  }
  const error = new Error(answer.message ?? `ComfyUI answered with status ${response.status}.`);
  error.param = answer.param;
  throw error;
}
