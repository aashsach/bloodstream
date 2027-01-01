// Chromium smoke test with an in-memory synthetic vowel instead of hardware.
import { once } from "node:events";
import { createRequire } from "node:module";
import assert from "node:assert/strict";
import { serve } from "./serve.mjs";

const require = createRequire(new URL("../../bridges/interop/package.json", import.meta.url));
const browser = await require("playwright").chromium.launch();
const server = serve(0);
try {
  await once(server, "listening");
  const page = await browser.newPage();
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  page.setDefaultTimeout(10000);
  await page.addInitScript(() => {
    navigator.mediaDevices.getUserMedia = async () => {
      const context = new AudioContext({ sampleRate: 48000 });
      const dest = context.createMediaStreamDestination();
      const source = context.createBufferSource();
      source.buffer = context.createBuffer(1, 48000, 48000);
      const samples = source.buffer.getChannelData(0);
      let phase = 0;
      for (let i = 0; i < samples.length; i++) {
        const t = i / 48000;
        phase += 2 * Math.PI * (110 + 10 * Math.sin(7 * t) + 16 * t) / 48000;
        for (const k of [1, 5, 6, 7, 10, 11, 12, 13]) {
          samples[i] += Math.sin(k * phase) / Math.sqrt(k) * 0.06 * (1 - Math.cos(8 * Math.PI * t));
        }
      }
      source.connect(dest);
      source.start(context.currentTime + 0.3);
      window.testStream = dest.stream;
      return dest.stream;
    };
  });
  const click = name => page.getByRole("button", { name, exact: true }).click();
  await page.goto(`http://127.0.0.1:${server.address().port}/`);
  await click("Side Streets");
  await page.fill("input", "Welcome to the show!");
  await click("Send");
  await click("Retry");
  await click("Record intro");
  await page.getByText(/^Voice take ·/).waitFor();
  assert.equal(await page.evaluate(() => testStream.getTracks()[0].readyState), "ended");
  await click("Replay");
  await page.waitForFunction(() => !document.querySelector("#play").disabled);
  await click("Keep");
  await page.locator("#done[aria-current]").waitFor();
  await page.setViewportSize({ width: 360, height: 780 });
  await click("Start over");
  assert.equal(await page.locator("#log p").count(), 1);
  assert.equal(await page.evaluate(() => document.body.scrollWidth <= innerWidth), true);
  assert.equal(await page.getByRole("alert").textContent(), "");
  assert.deepEqual(errors, []);
  console.log("Recording booth passed in Chromium");
} finally {
  server.close();
  await browser.close();
}
