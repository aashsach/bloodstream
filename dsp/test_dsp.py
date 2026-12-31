"""Offline model and signal tests. Build Bloodstream for the final loopback check."""

import os
import subprocess
import time
import unittest
from pathlib import Path
from unittest.mock import Mock

import numpy as np
from frontend import BLOCK, DEVICE_RATE, EchoCanceller, FrontEnd, N, Suppressor, Turns
from microphone import Conversation, Playback, connect_server

BINARY = Path(__file__).resolve().parents[1] / "bloodstream"


def vowel():
    """Short synthetic vowel with moving formants and a varying pitch."""
    t = np.arange(20 * BLOCK) / DEVICE_RATE
    freq = 110 + 10 * np.sin(7 * t) + 16 * t
    phase = 2 * np.pi * np.cumsum(freq) / DEVICE_RATE
    formants = (700 + 120 * np.sin(16 * t), 1300 + 230 * np.cos(9 * t), 2400)
    signal = np.zeros_like(t)
    for k in range(1, 35):
        gain = 0.15 + sum(np.exp(-(((k * freq - a) / 100) ** 2)) for a in formants)
        signal += np.sin(k * phase) * gain / np.sqrt(k)
    return signal * 0.06 * (1 - np.cos(2 * np.pi * 4 * t))


def utterance():
    frontend = FrontEnd()
    silence = np.zeros(BLOCK)
    for block in vowel().reshape(-1, BLOCK):
        yield frontend.process(block, silence)
    for _ in range(48):
        yield frontend.process(silence, silence)


class TestSignals(unittest.TestCase):
    def test_silero(self):
        # Real bundled ONNX inference, including recurrent state and silence.
        turns = Turns()
        messages = []
        scores = []
        for pcm, score in utterance():
            self.assertEqual(len(pcm), N * 2)
            scores.append(score)
            messages.append(turns.step(pcm, score))
        self.assertGreater(max(scores), 0.7)
        self.assertLess(scores[-1], 0.1)
        self.assertEqual(sum(onset for onset, _, _ in messages), 1)
        self.assertEqual(sum(end for _, _, end in messages), 1)

    def test_delayed_echo(self):
        rng = np.random.default_rng(445)
        played = rng.normal(0, 0.1, 200 * N)
        mic = 0.7 * np.roll(played, 1234) + 0.25 * np.roll(played, 2021)
        audio = EchoCanceller()
        out = np.concatenate(
            [
                audio.process(m, p)
                for m, p in zip(mic.reshape(-1, N), played.reshape(-1, N))
            ]
        )
        self.assertLess(np.std(out[-10 * N :]), 0.1 * np.std(mic[-10 * N :]))
        learned = audio.weights.copy()
        near = rng.normal(0, 0.1, N)
        before = audio.process(np.zeros(N), np.zeros(N), freeze=True)
        self.assertEqual(before.size, N)
        audio.process(near, np.zeros(N), freeze=True)
        np.testing.assert_array_equal(audio.weights, learned)

    def test_stationary_noise_and_speech_hold(self):
        rng = np.random.default_rng(220)
        noise = rng.normal(0, 0.01, (100, N))
        model = Suppressor()
        filtered = np.array([model.process(frame) for frame in noise])
        self.assertLess(np.std(filtered[-10:]), 0.6 * np.std(noise[-10:]))
        prior = model.noise.copy()
        tone = 0.2 * np.sin(np.arange(N) * 2 * np.pi / 32)
        for _ in range(3):
            output = model.process(tone, freeze=True)
        self.assertGreater(np.std(output), 0.9 * np.std(tone))
        np.testing.assert_array_equal(prior, model.noise)

    def test_interrupt_flushes_playback(self):
        ws = Mock()
        playback = Playback()
        client = Conversation(ws, playback, Turns(quiet_frames=1))
        for score in (0.9, 0.9, 0.1):
            client.advance(b"ab", score)
        ws.send.assert_called_with("turn_end")
        client.receive(b"cd" * 480)
        client.advance(b"ef", 0.9)
        self.assertEqual(playback.pending, 960)
        client.advance(b"gh", 0.9)
        self.assertEqual(
            [call.args[0] for call in ws.send.call_args_list][-2:],
            ["interrupt", b"efgh"],
        )
        client.receive(b"stale!")
        self.assertEqual(playback.pending, 0)
        client.receive("interrupted")
        client.receive(b"\x00\x40" * 100)
        buf = np.empty(BLOCK, np.float32)
        playback.render(buf)
        self.assertEqual(buf[1], 0.5)
        self.assertFalse(buf[200:].any())

    def test_turn_length_bound(self):
        turns = Turns()
        for _ in range(1799):
            self.assertFalse(turns.step(b"ab", 0.99)[2])
        self.assertTrue(turns.step(b"ab", 0.99)[2])

    @unittest.skipUnless(
        BINARY.is_file() and not os.getenv("DSP_SKIP_LOOPBACK"),
        "build the server to exercise the WebSocket",
    )
    def test_mock_server(self):
        with subprocess.Popen(
            [BINARY, "stream-mock"],
            env={"BLOODSTREAM_PORT": "0", "BLOODSTREAM_TOKEN": "fixture-token"},
            text=True,
            stdout=subprocess.PIPE,
        ) as proc:
            try:
                url = proc.stdout.readline().split()[-1]
                with connect_server(url, "fixture-token") as ws:
                    playback = Playback()
                    client = Conversation(ws, playback, Turns())
                    for pcm, score in utterance():
                        client.advance(pcm, score)
                    self.assertTrue(client.awaiting)
                    deadline = time.monotonic() + 4
                    while client.awaiting:
                        self.assertLess(time.monotonic(), deadline)
                        client.poll()
                        time.sleep(0.01)
                    self.assertEqual(playback.pending, 11520)
                    ws.send("end")
                self.assertEqual(proc.wait(timeout=4), 0)
            finally:
                if proc.poll() is None:
                    proc.kill()


if __name__ == "__main__":
    unittest.main()
