// Browser and Node host. No borrowed view into Wasm memory survives a callback.
import { validateAudio } from "./pipeline.js";
export * from "./pipeline.js";
export * from "./providers.js";

const encoder = new TextEncoder();
const decoder = new TextDecoder("utf-8", { fatal: true });
const limit = 65536;

export async function loadWasm(source) {
  if (typeof source === "string" || source instanceof URL) {
    const response = await fetch(source);
    if (!response.ok) throw new Error("Wasm download failed: HTTP " + response.status);
    source = await response.arrayBuffer();
  }
  const module = source instanceof WebAssembly.Module ? source : await WebAssembly.compile(source);
  const api = new WebAssembly.Instance(module).exports;
  if (!api.flow_new || !api.vad_silero_new) throw new Error("Rebuild bloodstream.wasm with flow and Silero support");
  api.__wasm_call_ctors?.();
  return {
    exports: api,
    alloc(bytes) {
      if (!Number.isSafeInteger(bytes) || bytes < 1 || bytes > 0x7fffffff) throw new RangeError("Invalid allocation size");
      const ptr = api.blood_alloc(bytes, 16) >>> 0;
      if (!ptr) throw new Error("Wasm allocation failed");
      return ptr;
    },
    free(ptr, bytes) { api.blood_free(ptr, bytes); }
  };
}

function send(runtime, text, fn, max = limit) {
  const data = encoder.encode(text);
  if (!data.length || data.length > max) throw new RangeError("Expected 1–" + max + " UTF-8 bytes");
  const ptr = runtime.alloc(data.length);
  try {
    new Uint8Array(runtime.exports.memory.buffer, ptr, data.length).set(data);
    return fn(ptr, data.length);
  } finally {
    runtime.free(ptr, data.length);
  }
}

function poll(runtime, handle, generation) {
  const api = runtime.exports;
  for (let size = 4096; size <= 16 * 1024 * 1024; size *= 2) {
    const ptr = runtime.alloc(size);
    try {
      const length = api.flow_poll(handle, generation, ptr, size);
      if (length === -2) continue;
      if (length <= 0 || length > size) throw new Error("Cannot read pending Wasm task");
      return JSON.parse(decoder.decode(new Uint8Array(api.memory.buffer, ptr, length)));
    } finally {
      runtime.free(ptr, size);
    }
  }
  throw new RangeError("Model request exceeds 16 MiB");
}

function objectJSON(value) {
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new TypeError("Expected a JSON object");
  return JSON.stringify(value);
}

function graph(options, tools) {
  const flow = options.flow ?? {
    initial: "main",
    nodes: { main: { instructions: options.instructions, tools: [...tools.keys()] } }
  };
  for (const node of Object.values(flow.nodes)) {
    if (typeof node.instructions !== "string" || !node.instructions.trim()) throw new TypeError("Missing node instructions");
  }
  const nodes = Object.entries(flow.nodes).map(([name, node]) => ({
    name,
    prompt: options.flow && options.instructions
      ? options.instructions + "\n" + node.instructions : node.instructions,
    tools: (node.tools ?? []).map(key => {
      const tool = tools.get(key);
      if (typeof tool?.execute !== "function") throw new TypeError("Missing tool handler: " + key);
      return { name: key, description: tool.description ?? key,
        parameters: objectJSON(tool.parameters ?? { type: "object", properties: {} }) };
    }),
    terminal: node.terminal ?? false,
    wait_for_user: node.waitForUser ?? false,
    reset: node.reset ?? false
  }));
  return { initial: flow.initial, nodes, max_calls: options.maxCalls ?? 8, max_history: options.maxHistory ?? 132 };
}

function request(task) {
  return {
    node: task.node, prompt: task.prompt,
    history: task.history.map(({role, content, call, call_id}) => ({
      role, content, ...(call?.name ? {call: {...call, arguments: JSON.parse(call.arguments)}} : {}),
      ...(call_id ? {callId: call_id} : {})
    })),
    tools: task.tools.map(tool => ({...tool, parameters: JSON.parse(tool.parameters)}))
  };
}

// Settle immediately even if a third-party provider ignores its AbortSignal.
function invoke(fn, input, signal) {
  signal.throwIfAborted();
  return new Promise((resolve, reject) => {
    const abort = () => reject(signal.reason);
    signal.addEventListener("abort", abort, { once: true });
    Promise.resolve().then(() => {
      signal.throwIfAborted();
      return fn(input, {signal});
    }).then(resolve, reject).finally(() => signal.removeEventListener("abort", abort));
  });
}

export class Agent {
  #runtime;
  #handle;
  #providers;
  #tools;
  #active;
  #finished = false;
  #sequence = 0;

  constructor(runtime, options) {
    if (typeof options.model !== "function") throw new TypeError("Provide a model callback");
    this.#runtime = runtime;
    this.#providers = {model: options.model, stt: options.stt, tts: options.tts};
    this.#tools = new Map(Object.entries(options.tools ?? {}));
    const config = graph(options, this.#tools);
    this.#handle = send(runtime, JSON.stringify(config), runtime.exports.flow_new);
    if (!this.#handle) throw new Error("Invalid flow configuration. Check node prompts, tools, initial node and limits");
  }

  get finished() { return this.#finished; }
  get busy() { return !!this.#active; }

  interrupt() {
    const turn = this.#active;
    if (!turn) return false;
    this.#active = undefined;
    if (turn.generation) this.#runtime.exports.flow_interrupt(this.#handle, turn.generation);
    turn.controller.abort();
    return true;
  }

  close() {
    const handle = this.#handle;
    if (!handle) return;
    this.#handle = 0n;
    this.#runtime.exports.flow_drop(handle);
    const active = this.#active;
    this.#active = undefined;
    active?.controller.abort();
  }

  // Bound so an agent can be inserted directly into a Pipeline.
  process = async (frame, options) => {
    const result = await this.turn(frame.type === "text" ? frame.text : frame, options);
    return result.audio ?? {type: "text", text: result.reply};
  };

  async turn(input, {signal: external} = {}) {
    if (!this.#handle || this.#finished) throw new Error("Agent is closed or finished");
    if (this.busy) throw new Error("Agent is busy. Interrupt the current turn first");
    external?.throwIfAborted();
    const turn = {controller: new AbortController(), generation: 0n};
    const {signal} = turn.controller;
    const cancel = () => { if (this.#active === turn) this.interrupt(); };
    this.#active = turn;

    const runtime = this.#runtime;
    const {model, stt, tts} = this.#providers;
    try {
      external?.addEventListener("abort", cancel, {once: true});
      if (typeof input !== "string") {
        validateAudio(input);
        if (!stt) throw new TypeError("Audio input requires an stt callback");
        input = await invoke(stt, input, signal);
      }
      signal.throwIfAborted();
      if (typeof input !== "string" || !input.trim()) throw new TypeError("Expected a non-empty transcript");
      const generation = send(runtime, input, (p,n) => runtime.exports.flow_begin(this.#handle,p,n), 4096);
      if (!generation) throw new Error("Wasm rejected transcript");
      turn.generation = generation;
      for (;;) {
        const task = poll(runtime, this.#handle, generation);
        let response, result;
        if (task.kind === "model") {
          const answer = await invoke(model, request(task), signal);
          response = typeof answer === "string" ? {kind: "text", text: answer} : {
            kind: "call", id: answer.id ?? "call-" + ++this.#sequence,
            name: answer.name, arguments: objectJSON(answer.arguments)
          };
        } else if (task.kind === "tool") {
          const tool = this.#tools.get(task.name);
          if (!tool) throw new Error("Unknown tool: " + task.name);
          const value = await invoke(tool.execute, JSON.parse(task.arguments), signal);
          response = {kind: "result", content: value.content, next: value.next ?? ""};
        } else if (task.kind === "speech") {
          result = {node: task.node, reply: task.reply, finished: task.finished};
          if (tts) {
            result.audio = await invoke(tts, task.reply, signal);
            validateAudio(result.audio);
          }
          response = {kind: "commit"};
        } else {
          throw new Error("Unknown Wasm task");
        }
        signal.throwIfAborted();
        const ok = send(runtime, JSON.stringify(response), (p,n) =>
          runtime.exports.flow_resume(this.#handle, generation, BigInt(task.task), p, n));
        if (!ok) throw new Error("Wasm rejected " + task.kind + " response. Check tools, transitions and limits");
        if (result) {
          this.#finished = result.finished;
          this.#active = undefined;
          return result;
        }
      }
    } finally {
      external?.removeEventListener("abort", cancel);
      cancel();
    }
  }
}
