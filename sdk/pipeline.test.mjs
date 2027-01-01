import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import { EnergyVAD, Pipeline, SileroVAD, Speaker, loadWasm, resample } from "./index.js";

const runtime = await loadWasm(await readFile(new URL("../wasm/bloodstream.wasm", import.meta.url)));
const frame = (value, rate = 16000) => ({ type: "audio", rate, pcm: new Int16Array(rate / 50).fill(value) });
const text = { type: "text", text: "hello" };

test("processors compose audio and text, can drop frames and recover after an exception", async () => {
  const stages = [
    audio => resample(runtime, audio, 16000),
    async audio => audio.pcm[0] ? { type: "text", text: String(audio.pcm.length) } : null,
    input => ({ type: "text", text: input.text + " samples" })
  ];
  const pipeline = new Pipeline(stages);
  stages.length = 0;
  assert.equal(await pipeline.run(frame(0)), null);
  await assert.rejects(pipeline.run(text), TypeError);
  assert.deepEqual(await pipeline.run(frame(10, 48000)), { type: "text", text: "320 samples" });
  assert.throws(() => new Pipeline([{}]), TypeError);
  await assert.rejects(new Pipeline([() => undefined]).run(text), TypeError);
});

test("interrupt cancels active runs and ignores late results from uncooperative stages", async () => {
  let release;
  const stalled = new Promise(resolve => { release = resolve; });
  let calls = 0;
  const pipeline = new Pipeline([
    (input, { signal }) => {
      if (input.text === "hello") return stalled;
      signal.throwIfAborted();
      return input;
    },
    input => { calls++; return input; }
  ]);
  const a = pipeline.run(text);
  const b = pipeline.run(text);
  pipeline.interrupt();
  await Promise.all([a, b].map(result => assert.rejects(result, {name: "AbortError"})));
  release(text);
  await pipeline.run({ type: "text", text: "fresh" });
  assert.equal(calls, 1);
});

test("caller can cancel a single run before or during processing", async () => {
  const controller = new AbortController();
  let calls = 0;
  const pipeline = new Pipeline([input => { calls++; return input; }]);
  const active = pipeline.run(text, controller);
  controller.abort(new Error("provider timeout"));
  await assert.rejects(active, /provider timeout/);
  await assert.rejects(pipeline.run(text, controller), /provider timeout/);
  assert.equal(calls, 1);
});

test("resampler owns its samples and validates rates before Wasm coercion", () => {
  const audio = frame(-123, 44100);
  const output = resample(runtime, audio, 16000);
  audio.pcm.fill(0);
  assert.deepEqual(output, frame(-123));
  assert.deepEqual(resample(runtime, output, 48000), frame(-123, 48000));
  for (const rate of [7999, 48001, 16000.5, NaN, 2 ** 32 + 16000]) {
    assert.throws(() => resample(runtime, audio, rate), RangeError);
    assert.throws(() => resample(runtime, { ...audio, rate }, 16000), RangeError);
  }
  assert.throws(() => resample(runtime, { ...audio, pcm: new Int16Array(0) }, 16000), TypeError);
  assert.throws(() => resample(runtime, { ...audio, pcm: new Int16Array(60 * 44100 + 1) }, 16000), RangeError);
});

test("energy VAD resamples, bounds pre-roll, owns samples and ends with silence", () => {
  let starts = 0;
  const vad = new EnergyVAD(runtime, { silenceMs: 21, onStart: () => starts++ });
  try {
    for (let i = 1; i <= 14; i++) assert.equal(vad.push(frame(i)), null);
    const loud = frame(900, 48000);
    for (let i = 0; i < 3; i++) assert.equal(vad.push(loud), null);
    loud.pcm.fill(0);
    assert.equal(starts, 1);
    assert.equal(vad.push(loud), null);
    const result = vad.push(loud);
    assert.equal(result.rate, 16000);
    assert.equal(result.pcm.length, 15 * 320);
    assert.equal(result.pcm[0], 5);
    assert.equal(result.pcm[12 * 320], 900);
    assert.equal(result.pcm.at(-1), 0);
    vad.push(frame(900));
    vad.reset();
    vad.push(frame(900));
    vad.push(frame(900));
    assert.equal(starts, 1);
  } finally {
    vad.close();
  }
  vad.close();
  assert.throws(() => vad.push(frame(900)), /closed/);
  assert.throws(() => vad.reset(), /closed/);
});

test("Silero rejects constant energy and malformed input", () => {
  for (const threshold of [NaN, 0, 1.1, "0.5"]) {
    assert.throws(() => new SileroVAD(runtime, { threshold }), RangeError);
  }
  assert.throws(() => new EnergyVAD(runtime, { threshold: 32769 }), RangeError);
  assert.throws(() => new EnergyVAD(runtime, { silenceMs: -1 }), RangeError);
  const vad = new SileroVAD(runtime);
  try {
    assert.throws(() => vad.push({ ...frame(0), rate: 48000 }), /20 ms/);
    for (let i = 0; i < 40; i++) assert.equal(vad.push(frame(900)), null);
    for (let i = 0; i < 40; i++) assert.equal(vad.push(frame(0)), null);
  } finally {
    vad.close();
  }
});

test("a replaced playback cannot detach the next playback's cancellation", async () => {
  const original = globalThis.AudioContext;
  const sources = [];
  globalThis.AudioContext = class {
    createBuffer() { return { getChannelData: () => new Float32Array(320) }; }
    createBufferSource() {
      const source = {
        connect() {}, start() {}, disconnect() {},
        stop() { this.stopped = true; }
      };
      sources.push(source);
      return source;
    }
    close() { this.state = "closed"; }
  };
  try {
    const speaker = new Speaker();
    const a = speaker.play(frame(1));
    const b = speaker.play(frame(2));
    await assert.rejects(a, { name: "AbortError" });
    speaker.interrupt();
    assert.ok(sources[1].stopped);
    await assert.rejects(b, { name: "AbortError" });
    const c = speaker.play(frame(3));
    sources[2].onended();
    await c;
    await speaker.close();
    await assert.rejects(speaker.play(frame(4)), /closed/);
  } finally {
    if (original) globalThis.AudioContext = original;
    else delete globalThis.AudioContext;
  }
});

test("continuous speech segments include pre-roll, stay within 60 s and lose no samples", () => {
  let starts = 0;
  const vad = new EnergyVAD(runtime, { silenceMs: 20, onStart: () => starts++ });
  const utterances = [];
  const expected = new Int16Array((10 + 6100 + 1) * 320);
  try {
    for (let i = -20; i <= 6100; i++) {
      const sample = i < 0 ? i : i < 6100 ? 1000 + i : 0;
      if (i >= -10) expected.fill(sample, (i + 10) * 320, (i + 11) * 320);
      const audio = vad.push(frame(sample));
      if (audio) utterances.push(audio);
    }
    assert.equal(starts, 1);
    assert.equal(utterances.length, 3);
    let offset = 0;
    for (const { pcm } of utterances) {
      assert.ok(pcm.length <= 16000 * 60);
      assert.deepEqual(pcm, expected.subarray(offset, offset + pcm.length));
      offset += pcm.length;
    }
    assert.equal(offset, expected.length);
  } finally {
    vad.close();
  }
});
