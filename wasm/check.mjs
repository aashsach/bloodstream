import { readFile } from "node:fs/promises";
import { createRequire } from "node:module";

// Self-contained so the browser runs the same ABI checks as Node.
function check(bytes) {
  function expect(ok, label) {
    if (!ok) throw new Error(label);
  }

  const mod = new WebAssembly.Module(new Uint8Array(bytes));
  expect(WebAssembly.Module.imports(mod).length === 0, "unexpected host dependencies");
  const e = new WebAssembly.Instance(mod).exports;
  e.__wasm_call_ctors?.();

  const input = e.blood_alloc(1920, 16) >>> 0;
  const output = e.blood_alloc(640, 16) >>> 0;
  expect(input && output, "allocation failed");
  const samples = () => new Int16Array(e.memory.buffer, input, 960);
  const frame = () => new Int16Array(e.memory.buffer, output, 320);
  samples().set([-300, 0, 300, 600, 900, 1200]);
  expect(e.resample(input, 1920, 48000, 16000, output, 640) === 640, "frame length");
  expect(frame()[0] === 0 && frame()[1] === 900, "downsampled samples");
  expect(e.resample(input, 1920, 48000, 16000, output, 639) === -2, "short output");
  expect(e.resample(input, 1919, 48000, 16000, output, 640) === -1, "partial sample");
  expect(frame()[1] === 900, "output changed on error");

  const a = e.vad_new(600, 2);
  const b = e.vad_new(600, 2);
  expect(a && b && a !== b, "independent streams");
  expect(e.vad_new(0, 2) === 0n && e.vad_new(600, 501) === 0n, "invalid settings");
  const push = (handle) => e.vad_push(handle, output, 640);
  frame().fill(-900);
  expect(e.vad_push(a, output, 638) === -1, "partial frame");
  expect(push(a) === 0 && push(a) === 0 && push(b) === 0, "onset isolation");
  expect(push(a) === 1 && push(a) === 2, "start and speech");
  frame().fill(0);
  expect(push(a) === 2 && push(a) === 3 && push(a) === 0, "end and rearm");
  expect(e.vad_drop(a) === 1, "release");
  const c = e.vad_new(600, 2);
  expect(c && push(a) === -1 && e.vad_drop(a) === 0, "stale handle");
  frame().fill(900);
  for (let i = 1; i <= 3000; i++) {
    const event = i < 3 ? 0 : i === 3 ? 1 : i === 3000 ? 4 : 2;
    expect(push(c) === event, "continuous speech frame " + i);
  }
  expect(push(c) === 2, "speech continues after segment limit");
  expect(e.vad_drop(b) && e.vad_drop(c), "release remaining streams");

  expect(!e.vad_silero_new(0, 25) && !e.vad_silero_new(1001, 25) &&
    !e.vad_silero_new(500, 0) && !e.vad_silero_new(500, 501), "Silero settings");
  const voice = e.vad_silero_new(500, 25);
  const quiet = e.vad_silero_new(500, 25);
  expect(voice && quiet && e.vad_push(voice, output, 638) === -1, "Silero frame length");
  // A synthetic vowel with changing pitch and two bands of harmonics.
  let phase = 0;
  const transitions = [];
  for (let n = 0; n < 110; n++) {
    const pcm = frame();
    pcm.fill(0);
    for (let i = 0; n < 32 && i < pcm.length; i++) {
      const t = (n * 320 + i) / 16000;
      const hz = 110 + 10 * Math.sin(7 * t) + 16 * t;
      phase += 2 * Math.PI * hz / 16000;
      let value = 0;
      for (const k of [1, 5, 6, 7, 10, 11, 12, 13]) {
        value += Math.sin(k * phase) / Math.sqrt(k);
      }
      pcm[i] = value * 0.06 * (1 - Math.cos(8 * Math.PI * t)) * 32767;
    }
    const event = push(voice);
    if (event !== transitions.at(-1)) transitions.push(event);
    frame().fill(900);
    expect(push(quiet) === 0, "Silero rejects constant energy on a separate stream");
  }
  expect(transitions.join() === "0,1,2,3,0", "Silero vowel onset and release");
  expect(e.vad_drop(voice) && e.vad_drop(quiet) && push(voice) === -1, "Silero release");
  e.blood_free(output, 640);
  e.blood_free(input, 1920);

  const p = e.blood_alloc(11520, 16) >>> 0;
  const first = e.agent_new();
  const second = e.agent_new();
  expect(p && first && second && first !== second, "agent allocation");
  function begin(h, text) {
    const data = new TextEncoder().encode(text);
    new Uint8Array(e.memory.buffer, p, data.length).set(data);
    return e.agent_begin(h, p, data.length);
  }
  function turn(h, text) {
    const g = begin(h, text);
    expect(g, "begin " + text);
    expect(e.agent_step(h, g, p, 255) === -2, "short response buffer");
    for (let i = 0; i < 10; i++) {
      const n = e.agent_step(h, g, p, 256);
      expect(n >= 0, "step " + text);
      if (!n) continue;
      const result = JSON.parse(new TextDecoder().decode(new Uint8Array(e.memory.buffer, p, n)));
      expect(e.agent_step(h, g, p, 256) === -1, "duplicate completion");
      expect(e.agent_audio(h, p, 639) === -2, "short speech buffer");
      expect(e.agent_audio(h, p, 11520) === 11520, "synthesized PCM");
      const pcm = new Int16Array(e.memory.buffer, p, 5760);
      expect(pcm[12] === 1536 && pcm[36] === -1536, "mock pipeline waveform");
      return result;
    }
    throw new Error("agent stalled");
  }
  new Uint8Array(e.memory.buffer, p, 1)[0] = 255;
  expect(!e.agent_begin(first, p, 1) && !begin(first, "  "), "invalid transcript");
  expect(!e.vad_drop(first), "handle type mismatch");
  const old = begin(first, "morning");
  expect(old && !begin(first, "afternoon"), "one active turn");
  expect(e.agent_step(first, old, p, 256) === 0, "tool requested");
  expect(e.agent_step(first, old, p, 256) === 0, "tool resolved");
  expect(e.agent_interrupt(first, old) && !e.agent_interrupt(first, old), "interrupt");
  expect(turn(first, "yes").node === "choose", "interrupted selection rolled back");
  expect(e.agent_step(first, old, p, 256) === -1, "reject stale completion");
  expect(turn(first, "morning").node === "confirm", "offer");
  expect(turn(second, "afternoon").node === "confirm", "second offer");
  expect(turn(first, "actually afternoon").reply === "Confirm the afternoon appointment?", "correction");
  const confirmed = turn(first, "yes");
  expect(confirmed.finished && confirmed.reply === "Afternoon appointment booked.", "commit");
  expect(!begin(first, "no"), "terminal state");
  expect(turn(second, "no").node === "cancelled", "independent cancellation");
  expect(e.agent_drop(first) && e.agent_drop(second), "release agents");
  expect(!e.agent_drop(first) && !begin(first, "morning"), "stale agent");
  e.blood_free(p, 11520);
}

const bytes = await readFile(new URL("./bloodstream.wasm", import.meta.url));
check(bytes);
console.log("Wasm audio and agent checks passed in Node (" + bytes.length + " bytes)");
if (process.argv.includes("--chromium")) {
  const require = createRequire(new URL("../bridges/interop/package.json", import.meta.url));
  const browser = await require("playwright").chromium.launch();
  try {
    const page = await browser.newPage();
    await page.evaluate(check, Array.from(bytes));
    console.log("Wasm audio and agent checks passed in Chromium");
  } finally {
    await browser.close();
  }
}
