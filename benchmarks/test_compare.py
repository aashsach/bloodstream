"""Run with the benchmark interpreter and python -B benchmarks/test_compare.py."""

import json
import unittest
from unittest.mock import AsyncMock

import compare


class TraceTests(unittest.IsolatedAsyncioTestCase):
    async def test_split_packet_boundaries(self):
        for size in (640, 1280):
            parts = [
                compare.PCM[i : i + size] for i in range(0, len(compare.PCM), size)
            ]
            ws = AsyncMock()
            ws.recv.side_effect = parts
            lengths = await compare.split_echo(ws, "fixture")
            self.assertEqual(lengths, list(map(len, parts)))
            self.assertEqual(ws.send.await_count, 4)

    async def test_split_rejects_invalid_audio(self):
        for frame in (
            "turn_done",
            b"",
            b"x",
            bytes(len(compare.PCM)),
            compare.PCM + bytes(2),
        ):
            ws = AsyncMock()
            ws.recv.return_value = frame
            with self.assertRaises(AssertionError):
                await compare.split_echo(ws, "fixture")

    async def test_match_checks_content_and_order(self):
        ws = AsyncMock()
        ws.recv.side_effect = reversed(compare.PACKETS)
        with self.assertRaisesRegex(AssertionError, "order frame 0 mismatch"):
            await compare.exchange(ws, "order", (), compare.PACKETS)

    async def test_timed_turn_rejects_bad_completion(self):
        ws = AsyncMock()
        ws.recv.side_effect = (*compare.EXPECTED[:2], "interrupted")
        with self.assertRaisesRegex(AssertionError, "unexpected mock wire"):
            await compare.turn(ws)

    def test_published_samples(self):
        report = json.loads((compare.HERE / "phase8.json").read_text())
        self.assertEqual(list(compare.summarize(report["samples"])), report["summary"])
        self.assertEqual(len(report["traces"]), 10)
        self.assertEqual(sum(row["turns"] for row in report["summary"]), 450)
        for row in report["samples"]:
            times = zip(row["ttfa_ms"], row["turn_done_ms"], strict=True)
            self.assertTrue(all(0 < first <= done for first, done in times))


if __name__ == "__main__":
    unittest.main()
