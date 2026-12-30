// Runs inside the converter frame, before any ComfyUI code. It makes the frame
// a clean ComfyUI that can't affect the user's own tabs or settings.
(function isolate() {
  // ComfyUI works out its API address from the path, so pretend to be its page.
  history.replaceState(null, "", location.pathname.replace(/workflow-endpoints\/converter$/, ""));

  // Storage lives in memory and starts empty. Otherwise converted templates would
  // appear as drafts in the user's tabs, and the frame would share the client ID
  // that ComfyUI uses to tell tabs apart.
  const KEEP = new Set(["Comfy.userId", "Comfy.userName"]);
  const memory = new Map([[localStorage, new Map()], [sessionStorage, new Map()]]);
  const read = Storage.prototype.getItem;
  Object.assign(Storage.prototype, {
    getItem(key) {
      const own = memory.get(this);
      if (own.has(String(key))) return own.get(String(key));
      return KEEP.has(key) ? read.call(this, key) : null;
    },
    setItem(key, value) {
      memory.get(this).set(String(key), String(value));
    },
    removeItem(key) {
      memory.get(this).delete(String(key));
    },
    clear() {
      memory.get(this).clear();
    },
    key(index) {
      return [...memory.get(this).keys()][index] ?? null;
    },
  });
  Object.defineProperty(Storage.prototype, "length", {
    get() {
      return memory.get(this).size;
    },
  });

  // Nothing is sent to other tabs.
  BroadcastChannel.prototype.postMessage = () => {};

  // Nothing is changed on the server, such as settings or saved workflows.
  const send = window.fetch;
  window.fetch = (input, options) => {
    const method = (options?.method ?? input?.method ?? "GET").toUpperCase();
    if (method === "GET" || method === "HEAD") return send.call(window, input, options);
    return Promise.resolve(new Response("{}", { headers: { "Content-Type": "application/json" } }));
  };
})();
