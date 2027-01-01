"""Run with the webrtc extra, Playwright and Chromium headless shell.

Only synthetic audio and the local stream-mock backend are used.
"""

import asyncio
import os
import threading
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
        # aioice caches its mDNS lock by thread. Each isolated test uses a new loop.
        self.enterContext(patch("aioice.ice._mdns", threading.local()))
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

    @unittest.skipUnless(
        (ROOT / "wasm/bloodstream.wasm").is_file(), "Run sh wasm/build.sh"
    )
    async def test_wasm_booking_runs_offline_without_microphone(self):
        page = self.page
        await page.locator("#booking summary").click()
        await page.context.set_offline(True)
        field = page.get_by_label("Booking reply")
        for text, reply in [
            ("morning", "Confirm the morning appointment?"),
            ("actually afternoon", "Confirm the afternoon appointment?"),
            ("yes", "Afternoon appointment booked."),
        ]:
            await field.fill(text)
            await self.button("Send")
            await page.get_by_text(reply, exact=True).wait_for()
        self.assertTrue(await field.is_hidden())
        await self.button("Start over")
        await field.fill("yes")
        await self.button("Send")
        self.assertEqual(await page.locator("#booking-reply").inner_text(), "Morning or afternoon?")
        self.assertTrue(await page.evaluate("window.requested === undefined"))
        self.assertFalse(self.errors)

    @unittest.skipUnless(
        (ROOT / "wasm/bloodstream.wasm").is_file(), "Run sh wasm/build.sh"
    )
    async def test_local_wasm_onset_release_and_reconnect(self):
        page = self.page

        async def state(name):
            await page.locator(f'#local[data-state="{name}"]').wait_for()

        await state("Ready")
        await self.button("Start call")
        await page.get_by_text("Connected", exact=True).wait_for()
        await state("Quiet")
        self.assertIn("→ 16 kHz", await page.locator("#rate").inner_text())
        # Stop server-side events from driving the page. Local detection must
        # continue to work from microphone samples alone.
        await page.evaluate("session.channel.onmessage = null")
        await page.evaluate("tone.gain.value = .35")
        await state("Speech")
        await self.button("Mute")
        await state("Muted")
        await self.button("Unmute")
        await state("Speech")
        await page.evaluate("tone.gain.value = 0")
        await state("Quiet")
        await page.evaluate("window.oldSession = session")
        await self.button("Hang up")
        await state("Ready")
        await page.wait_for_function(
            "oldSession.context.state === 'closed' && oldSession.detector === null"
        )
        await self.button("Audio settings")
        await page.get_by_label("Silero for local speech detection").check()
        await self.button("Done")
        await self.button("Start call")
        await page.get_by_text("Connected", exact=True).wait_for()
        await state("Quiet")
        # The same tone triggers the server's RMS detector while Silero stays quiet.
        await page.evaluate("""() => {
            window.localEvents = [];
            session.detector.port.addEventListener("message", e => localEvents.push(e.data));
            tone.gain.value = .35;
        }""")
        await page.get_by_text("Speech detected").wait_for()
        await page.evaluate("tone.gain.value = 0")
        await page.get_by_text("Hello from Bloodstream.", exact=True).wait_for()
        self.assertNotIn(True, await page.evaluate("localEvents"))
        await state("Quiet")
        await self.button("Hang up")
        await state("Ready")
        self.assertFalse(self.errors)

    async def test_missing_wasm_preserves_webrtc(self):
        page = self.page
        await page.route("**/bloodstream.wasm", lambda route: route.fulfill(status=404))
        await page.reload()
        await page.locator('#local[data-state="Unavailable"]').wait_for()
        await self.button("Start call")
        await page.get_by_text("Connected", exact=True).wait_for()
        await page.evaluate("tone.gain.value = .35")
        await page.get_by_text("Speech detected").wait_for()
        await page.evaluate("tone.gain.value = 0")
        await page.get_by_text("Hello from Bloodstream.", exact=True).wait_for()
        await self.button("Hang up")
        self.assertFalse(self.errors)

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
