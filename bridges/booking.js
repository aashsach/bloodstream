// Use the same compiled module as the microphone monitor, with separate memory.
(async () => {
  if (document.documentElement.dataset.mode !== "mock") return;
  const module = await detector;
  if (!module) return;
  const panel = document.getElementById("booking");
  const form = document.getElementById("booking-form");
  const input = document.getElementById("booking-input");
  const reply = document.getElementById("booking-reply");
  const state = document.getElementById("booking-state");
  const reset = document.getElementById("booking-reset");
  const send = form.querySelector("[type=submit]");
  const api = new WebAssembly.Instance(module).exports;
  if (!api.agent_new) return;
  api.__wasm_call_ctors?.();
  const ptr = api.blood_alloc(4096, 16) >>> 0;
  if (!ptr) return;
  const encoder = new TextEncoder();
  const decoder = new TextDecoder();
  let handle = 0n;

  function show(node, text, finished) {
    state.textContent = "Wasm · " + node;
    reply.textContent = text;
    input.value = "";
    input.placeholder = node === "choose" ? "Type morning or afternoon" : "Type yes, no or a different time";
    input.hidden = send.hidden = finished;
  }

  function start() {
    if (handle) api.agent_drop(handle);
    handle = api.agent_new();
    panel.hidden = !handle;
    show("choose", "Morning or afternoon?", false);
  }

  reset.onclick = () => {
    start();
    input.focus();
  };
  form.onsubmit = event => {
    event.preventDefault();
    const text = input.value.trim();
    if (!text || input.hidden) return;
    const bytes = encoder.encode(text);
    new Uint8Array(api.memory.buffer, ptr, bytes.length).set(bytes);
    const generation = api.agent_begin(handle, ptr, bytes.length);
    for (let step = 0; generation && step < 20; step++) {
      const n = api.agent_step(handle, generation, ptr, 4096);
      if (n < 0) break;
      if (!n) continue;
      const result = JSON.parse(decoder.decode(new Uint8Array(api.memory.buffer, ptr, n)));
      show(result.node, result.reply, result.finished);
      (result.finished ? reset : input).focus();
      return;
    }
    if (generation) api.agent_interrupt(handle, generation);
    show("stopped", "This turn couldn't finish. Start over to try again.", true);
  };
  window.addEventListener("pagehide", event => {
    if (event.persisted) return;
    if (handle) api.agent_drop(handle);
    api.blood_free(ptr, 4096);
  });
  start();
  if (location.hash === "#booking") panel.open = true;
})().catch(() => { document.getElementById("booking").hidden = true; });
