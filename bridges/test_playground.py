"""End-to-end checks against local synthetic providers only."""

import asyncio
import os
import socket
import sys
import unittest
from pathlib import Path

from aiohttp import ClientSession
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidHandshake

from .client import backend_token, bridge
from .playground import backend

ROOT = Path(__file__).resolve().parents[1]


class PlaygroundTests(unittest.IsolatedAsyncioTestCase):
    async def test_events_interrupt_and_recovery(self):
        controls = asyncio.Queue()
        events = []
        audio = []
        cleared = asyncio.Event()
        finished = asyncio.Event()

        async def microphone():
            for _ in range(2):
                yield b"\x00\x10" * 320 * 6 + bytes(640 * 26)
                await cleared.wait()
            await asyncio.Event().wait()

        async def play(chunk):
            if not audio:
                controls.put_nowait("interrupt")
            audio.append(chunk)

        async def clear():
            cleared.set()

        def receive(event):
            events.append(event)
            if event["type"] == "turn_done":
                finished.set()

        async with backend() as (url, child):
            self.assertTrue(backend_token.get())
            with self.assertRaises(InvalidHandshake):
                async with connect(url + "/events", proxy=None):
                    self.fail("Unexpected unauthenticated upgrade")
            call = asyncio.create_task(
                bridge(
                    url, microphone(), play, clear, events=receive, controls=controls
                )
            )
            try:
                await asyncio.wait_for(finished.wait(), 6)
            finally:
                call.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await call
        self.assertIsNotNone(child.returncode)
        self.assertIsNone(backend_token.get())
        kinds = [e["type"] for e in events]
        self.assertEqual(kinds.count("interrupted"), 1)
        self.assertEqual(kinds.count("user-started-speaking"), 2)
        self.assertLess(
            kinds.index("bot-llm-text"), kinds.index("bot-started-speaking")
        )
        self.assertEqual(kinds.count("bot-stopped-speaking"), 2)
        metrics = [e for e in events if e["type"] == "metrics"]
        self.assertEqual(len(metrics), 1)
        self.assertEqual(metrics[0]["pcm_bytes"], 11520)
        self.assertEqual(metrics[0]["interrupted"], 1)

    async def test_launcher_and_shutdown(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-B",
            "-m",
            "bridges",
            "playground",
            "--port",
            str(port),
            "--no-open",
            cwd=ROOT,
            stdout=asyncio.subprocess.PIPE,
        )
        try:
            line = await asyncio.wait_for(proc.stdout.readline(), 8)
            url = f"http://127.0.0.1:{port}/"
            self.assertIn(f"Playground (mock) {url}", line.decode())
            async with (
                ClientSession() as session,
                session.get(url + "?mode=live") as resp,
            ):
                self.assertEqual(resp.status, 200)
                self.assertIn('data-mode="mock"', await resp.text())
                self.assertEqual(resp.headers["X-Frame-Options"], "DENY")
            if os.environ.get("BLOODSTREAM_TEST_SDK") == "1":
                sdk = await asyncio.create_subprocess_exec(
                    "node", "check.mjs", url, cwd=ROOT / "bridges/interop"
                )
                self.assertEqual(await asyncio.wait_for(sdk.wait(), 45), 0)
        finally:
            if proc.returncode is None:
                proc.terminate()
            self.assertEqual(await asyncio.wait_for(proc.wait(), 8), 0)
        with self.assertRaises(ConnectionRefusedError):
            await asyncio.open_connection("127.0.0.1", port)
