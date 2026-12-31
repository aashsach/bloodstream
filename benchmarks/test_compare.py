"""Run with the benchmark interpreter and python -B benchmarks/test_compare.py."""

import json
import unittest
from itertools import product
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

    async def test_streaming_turn_requires_the_exact_paced_tone(self):
        frames = compare.STREAM_EXPECTED
        self.assertEqual(len(frames), 13)
        self.assertEqual(frames[-1], "turn_done")
        self.assertEqual([len(p) for p in frames[:-1]], [960] * 12)
        # The triangle begins at zero, peaks after 12 samples, then falls.
        self.assertEqual(frames[0][0:4], b"\x00\x00\x80\x00")
        self.assertEqual(frames[0][24:26], b"\x00\x06")
        self.assertEqual(frames[0][72:74], b"\x00\xfa")
        ws = AsyncMock()
        ws.recv.side_effect = frames
        await compare.turn(ws, frames)
        self.assertEqual(ws.send.await_count, len(compare.PACKETS) + 1)
        ws.recv.side_effect = (*frames[:11], bytes(960), "turn_done")
        with self.assertRaisesRegex(AssertionError, "unexpected mock wire"):
            await compare.turn(ws, frames)

    async def test_streaming_trace_rejects_wrong_packet_duration(self):
        ws = AsyncMock()
        ws.recv.return_value = bytes(1920)
        with self.assertRaisesRegex(AssertionError, "frame 0 mismatch"):
            await compare.exchange(ws, "bad", (), compare.STREAM_EXPECTED)

    def test_published_samples(self):
        configurations = list(product(("bloodstream", "flowcat", "pipecat"), (1, 4)))
        for name, traces in (
            ("phase8", 10),
            ("event-buffered", 10),
            ("event-streaming", 3),
            ("native-buffered", 10),
            ("native-streaming", 3),
        ):
            with self.subTest(name=name):
                report = json.loads((compare.HERE / f"{name}.json").read_text())
                samples = report["samples"]
                self.assertEqual(list(compare.summarize(samples)), report["summary"])
                self.assertEqual(len(report["traces"]), traces)
                self.assertCountEqual(
                    [(row["engine"], row["sessions"]) for row in samples],
                    configurations * 3,
                )
                for row in samples:
                    self.assertEqual(len(row["ttfa_ms"]), 10 * row["sessions"])
                    times = zip(row["ttfa_ms"], row["turn_done_ms"], strict=True)
                    self.assertTrue(all(0 < first <= done for first, done in times))
                    self.assertGreater(row["server_cpu_ms_per_turn"], 0)
                    self.assertGreater(row["server_rss_mib"], 0)


if __name__ == "__main__":
    unittest.main()
