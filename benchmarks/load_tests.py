"""Offline admission policy tests. Run with the same dependencies as load.py."""

import asyncio
import unittest
from collections import Counter
from unittest.mock import AsyncMock, MagicMock, patch

import load
from websockets.exceptions import InvalidHandshake


class AdmissionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.errors = Counter()
        self.admission = asyncio.Semaphore(1)
        self.connect = self.enterContext(
            patch.object(load, "connect", new_callable=AsyncMock)
        )
        self.sleep = self.enterContext(
            patch.object(asyncio, "sleep", new_callable=AsyncMock)
        )

    async def dial(self, retries):
        return await load.dial(
            "ws://127.0.0.1", 2, self.admission, retries, self.errors
        )

    async def test_transient_reset_then_success(self):
        peer = object()
        self.connect.side_effect = [
            ConnectionResetError(),
            ConnectionAbortedError(),
            peer,
        ]
        self.assertIs(await self.dial(2), peer)
        self.assertEqual(self.connect.await_count, 3)
        self.assertEqual(
            self.errors, {"ConnectionResetError": 1, "ConnectionAbortedError": 1}
        )
        first, second = self.sleep.await_args_list
        self.assertGreater(first.args[0], 0)
        self.assertEqual(second.args[0], 2 * first.args[0])

    async def test_retry_budget_is_hard_limit(self):
        self.connect.side_effect = ConnectionResetError()
        self.assertIsNone(await self.dial(2))
        self.assertEqual(self.errors, {"ConnectionResetError": 3})
        self.assertEqual(self.connect.await_count, 3)
        self.assertEqual(self.sleep.await_count, 2)

    async def test_no_retry_on_rejected_upgrade(self):
        self.connect.side_effect = InvalidHandshake()
        self.assertIsNone(await self.dial(2))
        self.connect.assert_awaited_once()
        self.sleep.assert_not_awaited()

    async def test_partial_batch_never_sends_audio_or_reports_latency(self):
        peer = AsyncMock()
        self.connect.side_effect = [ConnectionResetError(), peer]
        server = MagicMock()
        server.stdout.readline.return_value = "Listening on ws://127.0.0.1:8765"
        with (
            patch.object(load.subprocess, "Popen") as popen,
            patch.object(load.psutil, "Process"),
        ):
            popen.return_value.__enter__.return_value = server
            report = await load.measure("fixture", 2, 1, 0, burst=True)
        self.assertEqual(report["attempts"], 2)
        self.assertEqual(report["turns"], 0)
        self.assertEqual(report["failed_sessions"], 1)
        self.assertEqual(report["connection_errors"], {"ConnectionResetError": 1})
        self.assertNotIn("first_audio_ms", report)
        peer.close.assert_awaited_once()
        peer.send.assert_not_awaited()
        server.terminate.assert_called_once()


if __name__ == "__main__":
    unittest.main()
