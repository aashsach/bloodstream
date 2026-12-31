"""Exercise the direct WebRTC call path exclusively against a local provider."""

import asyncio
import json
import math
import os
import socket
import struct
import sys
import threading
import unittest
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription

from . import realtime
from .test_browser import ROOT, SYNTHETIC, async_playwright
from .webrtc import Speaker, create_app

KEY = "fixture-never-exposed-to-client"
OFFER = {"sdp": "v=0\r\nm=audio 9\r\nm=application 9\r\n", "type": "offer"}
CALLS = "/v1/realtime/calls"
CALL = "/v1/realtime/calls/rtc_123"


class RealtimeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(
            patch.dict(os.environ, {"OPENAI_REALTIME_VAD": "semantic_vad"})
        )
        self.offers = []
        self.hung_up = asyncio.Event()
        self.direct = realtime.Realtime(KEY)
        self.answer = None
        provider = web.Application()
        provider.router.add_post(CALLS, self.create_call)
        provider.router.add_post(CALL + "/hangup", self.hang_up)
        server = await self.enterAsyncContext(TestServer(provider))
        self.enterContext(patch.object(realtime, "CALLS", str(server.make_url(CALLS))))
        self.client = await self.enterAsyncContext(
            TestClient(TestServer(create_app(None, realtime=self.direct)))
        )
        self.headers = {
            "Authorization": f"Bearer {self.direct.code}",
            "Origin": str(self.client.make_url("/")).rstrip("/"),
        }

    async def create_call(self, request):
        self.assertEqual(request.headers["Authorization"], f"Bearer {KEY}")
        self.assertEqual(request.content_type, "multipart/form-data")
        parts = await request.post()
        config = json.loads(parts["session"])
        self.assertEqual(config["type"], "realtime")
        self.assertEqual(
            config["audio"]["input"]["turn_detection"]["type"], "semantic_vad"
        )
        sdp = parts["sdp"].decode()
        self.offers.append(sdp)
        if self.answer:
            return await self.answer(sdp)
        return web.Response(text="v=0\r\n", headers={"Location": CALL})

    async def hang_up(self, request):
        self.assertEqual(request.headers["Authorization"], f"Bearer {KEY}")
        self.hung_up.set()
        return web.Response(status=204)

    async def test_access_and_cleanup(self):
        page = await self.client.get("/?mode=mock")
        html = await page.text()
        self.assertIn('data-mode="realtime"', html)
        self.assertNotIn(KEY, html)
        self.assertNotIn(self.direct.code, html)
        for headers in (
            {},
            {"Origin": self.headers["Origin"]},
            {"Authorization": self.headers["Authorization"]},
            {**self.headers, "Origin": "https://example.org"},
            {**self.headers, "Host": "malicious.example"},
            {**self.headers, "Authorization": "Bearer invalid"},
        ):
            result = await self.client.post(
                "/api/realtime", json=OFFER, headers=headers
            )
            self.assertEqual(result.status, 403)
        for payload in ({**OFFER, "session": {}}, {"type": "offer", "sdp": "v=0\r\n"}):
            result = await self.client.post(
                "/api/realtime", json=payload, headers=self.headers
            )
            self.assertEqual(result.status, 400)
        self.assertFalse(self.offers)
        for status in (200, 409):
            result = await self.client.post(
                "/api/realtime", json=OFFER, headers=self.headers
            )
            self.assertEqual(result.status, status)
            self.assertNotIn(KEY, await result.text())
            self.assertNotIn(CALL, await result.text())
        self.assertEqual(self.offers, [OFFER["sdp"]])
        await self.client.close()
        self.assertTrue(self.hung_up.is_set())

    async def test_private_errors_expiry_and_redirects(self):
        async def redirect(_sdp):
            return web.Response(
                status=307, headers={"Location": CALL + "/hangup"}, text=KEY
            )

        self.answer = redirect
        result = await self.client.post(
            "/api/realtime", json=OFFER, headers=self.headers
        )
        self.assertEqual(result.status, 502)
        self.assertNotIn(KEY, await result.text())
        self.assertNotIn("Location", result.headers)
        self.assertFalse(self.hung_up.is_set())
        self.direct.deadline = 0
        result = await self.client.post(
            "/api/realtime", json=OFFER, headers=self.headers
        )
        self.assertEqual(result.status, 410)
        self.assertEqual(len(self.offers), 1)

    async def test_offline_launcher(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-B",
            "-m",
            "bridges",
            "playground",
            "--realtime",
            "--no-open",
            "--port",
            str(port),
            cwd=ROOT,
            env={"OPENAI_API_KEY": KEY},
            stdout=asyncio.subprocess.PIPE,
        )
        try:
            line = await asyncio.wait_for(process.stdout.readline(), 8)
            code = await asyncio.wait_for(process.stdout.readline(), 3)
            self.assertIn(b"Playground (realtime)", line)
            self.assertIn(b"Local access code", code)
            self.assertNotIn(KEY.encode(), line + code)
        finally:
            if process.returncode is None:
                process.terminate()
            self.assertEqual(await asyncio.wait_for(process.wait(), 8), 0)

    @unittest.skipUnless(async_playwright, "Requires Playwright and Chromium")
    async def test_direct_media_transcript_and_interrupt(self):
        # aioice caches its multicast DNS lock per thread, but unittest runs
        # each fixture in a separate event loop on the same thread.
        self.enterContext(patch("aioice.ice._mdns", threading.local()))
        peer = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        self.addAsyncCleanup(peer.close)
        opened = asyncio.get_running_loop().create_future()
        messages = asyncio.Queue()

        @peer.on("datachannel")
        def connected(channel):
            channel.on("message", lambda data: messages.put_nowait(json.loads(data)))
            channel.send(json.dumps({"type": "session.created"}))
            opened.set_result(channel)

        speaker = Speaker()

        async def answer(sdp):
            await peer.setRemoteDescription(
                RTCSessionDescription(sdp=sdp, type="offer")
            )
            peer.addTrack(speaker)
            await peer.setLocalDescription(await peer.createAnswer())
            return web.Response(
                text=peer.localDescription.sdp, headers={"Location": CALL}
            )

        self.answer = answer
        playwright = await self.enterAsyncContext(async_playwright())
        browser = await playwright.chromium.launch(
            args=["--use-fake-device-for-media-stream", "--mute-audio"]
        )
        self.addAsyncCleanup(browser.close)
        page = await browser.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.set_default_timeout(8000)
        await page.add_init_script(SYNTHETIC)
        await page.goto(str(self.client.make_url("/")))
        await page.locator("#call").click()
        self.assertFalse(await page.evaluate("!!window.track"))
        await page.get_by_label("Local access code").fill(self.direct.code)
        await page.locator("#call").click()
        channel = await asyncio.wait_for(opened, 12)
        self.assertEqual(channel.label, "oai-events")
        await page.get_by_text("Connected", exact=True).wait_for()
        await page.evaluate("tone.gain.value=.3")
        async with asyncio.timeout(5):
            while True:
                frame = await peer.getReceivers()[0].track.recv()
                if max(memoryview(frame.planes[0]).cast("h")) > 1000:
                    break
        await page.evaluate("tone.gain.value=0")
        for event in [
            {"type": "input_audio_buffer.speech_started"},
            {"type": "input_audio_buffer.speech_stopped", "item_id": "u1"},
            {"type": "response.created", "response": {"id": "r1"}},
            {
                "type": "response.output_audio_transcript.delta",
                "item_id": "a1",
                "response_id": "r1",
                "delta": "Hello",
            },
            {
                "type": "conversation.item.input_audio_transcription.completed",
                "item_id": "u1",
                "transcript": "<strong>Test</strong>",
            },
            {"type": "output_audio_buffer.started", "response_id": "r1"},
        ]:
            channel.send(json.dumps(event))
        tone = b"".join(
            struct.pack("<h", int(16000 * math.sin(i * 0.1))) for i in range(480)
        )
        for _ in range(12):
            await speaker.samples.put(tone)
        await page.get_by_text("Agent speaking", exact=True).wait_for()
        await page.wait_for_function("""async () => {
            const stats = await session.peer.getStats();
            return [...stats.values()].some(s => s.type === "inbound-rtp" && s.totalAudioEnergy > 0);
        }""")
        self.assertEqual(await page.locator(".entry.agent p").inner_text(), "Hello")
        self.assertEqual(
            await page.locator(".entry.user p").inner_text(), "<strong>Test</strong>"
        )
        await page.locator("#interrupt").click()
        self.assertEqual(
            await asyncio.wait_for(messages.get(), 2),
            {"type": "response.cancel", "response_id": "r1"},
        )
        self.assertEqual(
            await asyncio.wait_for(messages.get(), 2),
            {"type": "output_audio_buffer.clear"},
        )
        await page.locator("#call").click()
        await asyncio.wait_for(self.hung_up.wait(), 5)
        self.assertTrue(await page.evaluate("track.readyState === 'ended'"))
        self.assertFalse(errors)
