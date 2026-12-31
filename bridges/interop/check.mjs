import { chromium } from "playwright";
import { build } from "esbuild";
import assert from "node:assert/strict";
import { mkdtemp, writeFile, rm } from "node:fs/promises";
import { join } from "node:path";
import { tmpdir } from "node:os";

// A deterministic repeating mic fixture. Speak after the data channel opens.
function microphone() {
  const rate = 48000;
  const wave = Buffer.alloc(44 + 2 * rate * 4);
  wave.write("RIFF");
  wave.writeUInt32LE(wave.length - 8, 4);
  wave.write("WAVEfmt ", 8);
  wave.writeUInt32LE(16, 16);
  wave.writeUInt16LE(1, 20);
  wave.writeUInt16LE(1, 22);
  wave.writeUInt32LE(rate, 24);
  wave.writeUInt32LE(rate * 2, 28);
  wave.writeUInt16LE(2, 32);
  wave.writeUInt16LE(16, 34);
  wave.write("data", 36);
  wave.writeUInt32LE(wave.length - 44, 40);
  for (let i = rate; i < 2 * rate; i++)
    wave.writeInt16LE(Math.round(12000 * Math.sin(2 * Math.PI * 350 * i / rate)), 44 + 2 * i);
  return wave;
}

const url = new URL(process.argv[2] || "http://127.0.0.1:8090");
assert.equal(url.hostname, "127.0.0.1");
assert.equal(url.protocol, "http:");
const pageSource = await fetch(url.origin, {redirect: "error", signal: AbortSignal.timeout(3000)});
assert(pageSource.ok && (await pageSource.text()).includes('data-mode="mock"'),
  "Use the mock playground for this test.");
const dir = await mkdtemp(join(tmpdir(), "bs-interop-"));
const path = join(dir, "microphone.wav");
let browser;
try {
  await writeFile(path, microphone());
  const { outputFiles } = await build({ entryPoints: ["client.js"], bundle: true, write: false });
  browser = await chromium.launch({ args: [
    "--mute-audio", "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream",
    "--use-file-for-fake-audio-capture=" + path,
  ] });
  const page = await browser.newPage();
  // Serve a blank client at the bridge origin instead of using playground code.
  await page.route("**/*", route => {
    const request = new URL(route.request().url());
    if (request.origin !== url.origin) return route.abort();
    if (request.pathname === "/") return route.fulfill({contentType: "text/html", body: "<title>SDK</title>"});
    return route.continue();
  });
  page.on("pageerror", error => console.error(error.message));
  page.on("response", r => console.log(r.request().method(), r.url(), r.status()));
  await page.goto(url.origin);
  await page.addScriptTag({ content: outputFiles[0].text });
  await page.evaluate(() => {
    client.connect({ webrtcRequestParams: {endpoint: location.origin + "/api/offer"} })
      .catch(error => window.events.push(["Error", String(error)]));
  });
  await page.waitForFunction(() => window.events.some(([k,v]) =>
      k === "Error" || (k === "ServerMessage" && v.type === "turn_done")), null, { timeout: 15000 });
  {
    const events = await page.evaluate(() => window.events);
    console.log("SDK events", events.map(([key]) => key).join(", "));
    for (const name of ["BotReady", "RemoteAudio", "UserStartedSpeaking", "UserStoppedSpeaking",
      "UserTranscript", "BotLlmText", "BotStartedSpeaking", "BotStoppedSpeaking", "Metrics"])
      assert(events.some(([k]) => k === name), "Missing " + name);
    assert(events.some(([k,v]) => k === "UserTranscript" && v.text === "Hello" && v.final));
    assert(events.some(([k,v]) => k === "ServerMessage" && v.pcm_bytes === 11520));
    assert(!events.some(([k]) => k === "Error"));
  }
  await page.evaluate(() => client.disconnect());
} finally {
  await browser?.close();
  await rm(dir, {recursive: true, force: true});
}
