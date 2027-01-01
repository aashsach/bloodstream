import { readFile } from "node:fs/promises";
import { createRequire } from "node:module";

// Everything inside check runs unchanged in Node and in a Chromium page.
function check(bytes) {
  function expect(ok, label) {
    if (!ok) throw Error(label);
  }
  const e = new WebAssembly.Instance(new WebAssembly.Module(new Uint8Array(bytes))).exports;
  e.__wasm_call_ctors?.();
  const encoder = new TextEncoder();
  const decoder = new TextDecoder("utf-8", { fatal: true });
  const capacity = 131072;
  const ptr = e.blood_alloc(capacity, 16) >>> 0;
  expect(ptr, "allocation");
  function send(fn, value, ...args) {
    const data = value instanceof Uint8Array ? value :
      encoder.encode(typeof value === "string" ? value : JSON.stringify(value));
    new Uint8Array(e.memory.buffer, ptr, data.length).set(data);
    return fn(...args, ptr, data.length);
  }
  function poll(h, g) {
    const n = e.flow_poll(h, g, ptr, capacity);
    expect(n > 0, "poll failed: " + n);
    return JSON.parse(decoder.decode(new Uint8Array(e.memory.buffer, ptr, n)));
  }

  const lookup = { name: "lookup", description: "Find a train", parameters: '{"type":"object"}' };
  const start = { name: "start", prompt: "Help with trains.", tools: [lookup],
    terminal: false, reset: false, wait_for_user: false };
  const done = { ...start, name: "done", prompt: "Confirm.", tools: [], terminal: true };
  const config = { initial: "start", max_calls: 2, max_history: 8, nodes: [start, done] };
  const open = graph => send(e.flow_new, graph);
  expect(!open("{") && !open(new Uint8Array([255])) && !open(" ".repeat(65537)), "bad graph bytes");
  expect(!open({ ...config, nodes: [start, start] }) &&
    !open({ ...config, max_calls: 0 }) && !open({ ...config, initial: "missing" }) &&
    !open({ ...config, nodes: [{ ...start, terminal: true }] }), "invalid graphs");
  const h = open(config);
  const other = open(config);
  expect(h && other && other !== h, "independent flows");
  const begin = text => send(e.flow_begin, text, h);
  const resume = (g, task, response) => send(e.flow_resume, response, h, g, BigInt(task));
  expect(!begin(" ") && !begin("é".repeat(2049)) && !begin(new Uint8Array([255])), "bad transcripts");
  const g = begin("München → Zürich?");
  expect(g && !begin("busy"), "one active turn");
  expect(e.flow_poll(h, g, ptr, 1) === -2, "retry short buffer");
  const first = poll(h, g);
  expect(first.kind === "model" && first.prompt === start.prompt && first.node === "start" &&
    first.history.length === 1 && first.history[0].content === "München → Zürich?" &&
    first.tools[0].parameters === lookup.parameters, "model job");
  const call = { kind: "call", id: "t1", name: "lookup", arguments: '{"hour":10}' };
  expect(resume(g, first.task, call), "dispatch");
  const job = poll(h, g);
  expect(job.kind === "tool" && job.id === call.id && job.name === call.name &&
    job.arguments === call.arguments, "tool job");
  expect(!resume(g, first.task, call) && poll(h, g).task === job.task, "duplicate result");
  const result = { kind: "result", content: "10:15", next: "done" };
  expect(resume(g, job.task, result), "tool result");
  const second = poll(h, g);
  expect(second.node === "done" && second.tools.length === 0 &&
    second.history[1].call.id === call.id && second.history[2].call_id === call.id &&
    second.history[2].content === result.content, "transition and history");
  const text = { kind: "text", text: "Depart at 10:15." };
  expect(resume(g, second.task, text), "model text");
  const speech = poll(h, g);
  expect(speech.kind === "speech" && speech.reply === text.text && speech.finished, "preview terminal");
  expect(e.flow_interrupt(h, g) && !e.flow_interrupt(h, g), "interrupt synthesis");
  const retry = begin("Try again");
  expect(retry && retry !== g && !resume(g, speech.task, { kind: "commit" }), "stale generation");
  const preview = poll(h, retry);
  expect(preview.node === "start" && preview.history.length === 1, "rolled back tool and transcript");
  expect(resume(retry, preview.task, text), "retry");
  const commit = { kind: "commit" };
  expect(resume(retry, poll(h, retry).task, commit) && e.flow_poll(h, retry, ptr, capacity) === -1,
    "commit exactly once");
  const next = begin("New turn");
  expect(poll(h, next).history[1].content === text.text, "committed reply persisted");
  expect(!resume(next, poll(h, next).task, { ...call, name: "undeclared" }), "unauthorized tool");
  const bad = begin("Bad arguments");
  expect(bad && !resume(bad, poll(h, bad).task, { ...call, arguments: "[]" }), "bad arguments");
  for (const response of [{ kind: "result" }, { ...result, next: "nowhere" }]) {
    const invalid = begin("Reject malformed result");
    expect(resume(invalid, poll(h, invalid).task, call) &&
      !resume(invalid, poll(h, invalid).task, response), "invalid tool result");
  }
  const final = begin("Final");
  expect(resume(final, poll(h, final).task, call) && resume(final, poll(h, final).task, result) &&
    resume(final, poll(h, final).task, text) && resume(final, poll(h, final).task, commit) &&
    !begin("closed"), "terminal commit");
  const isolated = send(e.flow_begin, "Isolated", other);
  expect(poll(other, isolated).history.length === 1 && e.flow_drop(other), "isolated and drop pending");
  expect(e.flow_drop(h) && !e.flow_drop(h) && !begin("released"), "stale handle");
  // Entering a fresh context clears even this turn's earlier messages. Wait
  // for the next user message before allowing another lookup at this node.
  const fresh = open({ ...config, nodes: [start, { ...start, name: "fresh", reset: true, wait_for_user: true }] });
  const enter = send(e.flow_begin, "Reset", fresh);
  function answer(response) {
    return send(e.flow_resume, response, fresh, enter, BigInt(poll(fresh, enter).task));
  }
  expect(answer(call) && answer({ ...result, next: "fresh" }), "enter reset node");
  const empty = poll(fresh, enter);
  expect(empty.history.length === 0 && empty.tools.length === 0, "new context and wait for user");
  expect(answer(text) && answer(commit), "commit reset");
  const again = send(e.flow_begin, "Next question", fresh);
  expect(poll(fresh, again).tools.length === 1 && e.flow_drop(fresh), "tool available next turn");
  e.blood_free(ptr, capacity);
}

const bytes = await readFile(new URL("./bloodstream.wasm", import.meta.url));
check(bytes);
console.log("Configurable flow checks passed in Node");
if (process.argv.includes("--chromium")) {
  const require = createRequire(new URL("../bridges/interop/package.json", import.meta.url));
  const browser = await require("playwright").chromium.launch();
  try {
    const page = await browser.newPage();
    await page.evaluate(check, Array.from(bytes));
    console.log("Configurable flow checks passed in Chromium");
  } finally {
    await browser.close();
  }
}
