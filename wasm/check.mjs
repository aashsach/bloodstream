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
  e.blood_free(output, 640);
  e.blood_free(input, 1920);
}

const bytes = await readFile(new URL("./bloodstream.wasm", import.meta.url));
check(bytes);
console.log("Wasm audio checks passed in Node (" + bytes.length + " bytes)");
if (process.argv.includes("--chromium")) {
  const require = createRequire(new URL("../bridges/interop/package.json", import.meta.url));
  const browser = await require("playwright").chromium.launch();
  try {
    const page = await browser.newPage();
    await page.evaluate(check, Array.from(bytes));
    console.log("Wasm audio checks passed in Chromium");
  } finally {
    await browser.close();
  }
}
