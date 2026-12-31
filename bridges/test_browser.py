"""Run with the webrtc extra, Playwright and Chromium headless shell.

Only synthetic audio and the local stream-mock backend are used.
"""

import asyncio
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from aiohttp.test_utils import TestServer

from .webrtc import create_app

try:
    from playwright.async_api import async_playwright
except ImportError:
    async_playwright = None


ROOT = Path(__file__).resolve().parents[1]

# Replace the browser's microphone source with a test tone. Keep real RTCPeerConnection,
# Opus audio, data channels, VAD and rendering throughout the rest of the call.
SYNTHETIC = """
window.events = [];
const create = RTCPeerConnection.prototype.createDataChannel;
RTCPeerConnection.prototype.createDataChannel = function(...args) {
  const channel = create.apply(this, args);
  channel.addEventListener('message', e => {
    const packet = JSON.parse(e.data);
    events.push(packet.type === 'server-message' ? packet.data.type : packet.type);
  });
  return channel;
};
navigator.mediaDevices.getUserMedia = async ({audio}) => {
  window.requested = audio;
  const context = new AudioContext();
  const oscillator = context.createOscillator();
  const destination = context.createMediaStreamDestination();
  window.tone = context.createGain();
  tone.gain.value = 0;
  oscillator.connect(tone).connect(destination);
  oscillator.start();
  window.track = destination.stream.getAudioTracks()[0];
  return destination.stream;
};
"""


@unittest.skipUnless(async_playwright, "Requires Playwright and Chromium")
class BrowserTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch.dict(os.environ, {"BLOODSTREAM_TOKEN": "fixture"}))
        proc = await asyncio.create_subprocess_exec(
            os.getenv("BLOODSTREAM_BIN", ROOT / "bloodstream"),
            "stream-mock",
            "--serve",
            "--vad",
            env={"BLOODSTREAM_PORT": "0", "BLOODSTREAM_TOKEN": "fixture"},
            stdout=asyncio.subprocess.PIPE,
        )

        async def cleanup():
            if proc.returncode is None:
                proc.terminate()
            await proc.wait()

        self.addAsyncCleanup(cleanup)
        line = await asyncio.wait_for(proc.stdout.readline(), 5)
        self.assertTrue(line.startswith(b"Listening on ws://127.0.0.1:"))
        server = await self.enterAsyncContext(
            TestServer(create_app(line.decode().split()[-1], mode="mock"))
        )
        playwright = await self.enterAsyncContext(async_playwright())
        browser = await playwright.chromium.launch(
            args=["--use-fake-device-for-media-stream", "--mute-audio"]
        )
        self.addAsyncCleanup(browser.close)
        self.page = await browser.new_page(viewport={"width": 1280, "height": 800})
        self.page.set_default_timeout(10000)
        self.errors = []
        self.page.on("pageerror", lambda err: self.errors.append(str(err)))
        await self.page.add_init_script(SYNTHETIC)
        await self.page.goto(str(server.make_url("/")))

    async def button(self, name):
        await self.page.get_by_role("button", name=name, exact=True).click()

    async def test_audio_controls_and_reconnect(self):
        page = self.page
        await self.button("Audio settings")
        await page.get_by_label("Automatic gain").uncheck()
        await self.button("Done")
        await self.button("Start call")
        await page.get_by_text("Connected", exact=True).wait_for()
        self.assertEqual(
            await page.evaluate("requested"),
            {
                "autoGainControl": False,
                "noiseSuppression": True,
                "echoCancellation": True,
            },
        )
        await self.button("Mute")
        self.assertFalse(await page.evaluate("track.enabled"))
        await self.button("Unmute")
        self.assertTrue(await page.evaluate("track.enabled"))
        await page.evaluate("tone.gain.value = .35")
        await page.get_by_text("Speech detected").wait_for()
        await page.evaluate("tone.gain.value = 0")
        await page.get_by_text("Hello from Bloodstream.", exact=True).wait_for()
        await page.wait_for_function(
            "Number(document.querySelector('#total_ms').textContent) > 0"
        )
        self.assertEqual(await page.locator(".entry.user p").inner_text(), "Hello")
        await page.wait_for_function("""async () => {
            const stats = await session.peer.getStats();
            return [...stats.values()].some(s => s.type === "inbound-rtp" && s.totalAudioEnergy > 0);
        }""")
        self.assertIn("bot-started-speaking", await page.evaluate("events"))
        await page.evaluate("events.length = 0")
        await self.button("Interrupt")
        await page.wait_for_function("events.includes('interrupted')")
        await self.button("Clear transcript")
        self.assertEqual(await page.locator(".entry").count(), 0)
        await self.button("Hang up")
        self.assertTrue(await page.evaluate("track.readyState === 'ended'"))
        await self.button("Start call")
        await page.get_by_text("Connected", exact=True).wait_for()
        await self.button("Hang up")
        self.assertTrue(await page.evaluate("track.readyState === 'ended'"))
        self.assertFalse(self.errors)

    async def test_narrow_screen_and_failed_offer_cleanup(self):
        page = self.page
        await page.set_viewport_size({"width": 320, "height": 720})
        self.assertTrue(
            await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        )
        await page.route("**/api/offer", lambda route: route.fulfill(status=503))
        await self.button("Start call")
        await page.get_by_role("alert").wait_for()
        self.assertIn("503", await page.get_by_role("alert").inner_text())
        self.assertTrue(await page.evaluate("track.readyState === 'ended'"))
        self.assertTrue(
            await page.get_by_role("button", name="Start call").is_enabled()
        )
        self.assertFalse(self.errors)

    async def test_cancel_during_permission_prompt(self):
        page = self.page
        await page.evaluate("""() => {
            const mic = navigator.mediaDevices.getUserMedia;
            navigator.mediaDevices.getUserMedia = audio => new Promise(resolve => {
              window.grant = () => resolve(mic(audio));
            });
        }""")
        await self.button("Start call")
        await page.wait_for_function("typeof grant === 'function'")
        await self.button("Cancel")
        await page.evaluate("grant()")
        await page.wait_for_function("window.track?.readyState === 'ended'")
        self.assertTrue(
            await page.get_by_role("button", name="Start call").is_enabled()
        )
        self.assertFalse(self.errors)
