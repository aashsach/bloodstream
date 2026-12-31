"""Optional Silero microphone client for raw, explicit-turn stream-* servers."""

import argparse
import os
import sys
from collections import deque
from queue import Empty, Full, Queue
from threading import Event, Lock
from urllib.parse import urlsplit

import numpy as np
from frontend import BLOCK, DEVICE_RATE, FrontEnd, Turns
from websockets.sync.client import connect


class Playback:
    """Bound output latency and retain the exact PCM handed to the sound card."""

    def __init__(self):
        self.chunks = deque()
        self.pending = 0
        self.last = 0
        self.lock = Lock()

    def push(self, data):
        if not data or len(data) % 2:
            raise ValueError("Expected 24 kHz PCM16 from a raw stream server")
        raw = np.frombuffer(data, "<i2").astype(np.float32) / 32768
        up = np.empty(raw.size * 2, np.float32)
        with self.lock:
            if self.pending + up.size > DEVICE_RATE // 2:
                raise RuntimeError("Speaker queue exceeded 500 ms")
            # Interpolate across message boundaries, including a short final chunk.
            up[1::2] = raw
            up[0] = (self.last + raw[0]) * 0.5
            up[2::2] = (raw[:-1] + raw[1:]) * 0.5
            self.last = raw[-1]
            self.chunks.append(up)
            self.pending += up.size

    def clear(self):
        with self.lock:
            self.chunks.clear()
            self.pending = self.last = 0

    def render(self, dst):
        dst.fill(0)
        if not self.lock.acquire(blocking=False):
            return
        try:
            while self.chunks and dst.size:
                src = self.chunks[0]
                n = min(src.size, dst.size)
                dst[:n] = src[:n]
                dst = dst[n:]
                self.pending -= n
                if n == src.size:
                    self.chunks.popleft()
                else:
                    self.chunks[0] = src[n:]
        finally:
            self.lock.release()


class Conversation:
    def __init__(self, ws, playback, turns):
        self.ws = ws
        self.playback = playback
        self.turns = turns
        self.awaiting = False
        self.interrupts = 0

    def receive(self, data):
        if data == "interrupted":
            self.interrupts = max(0, self.interrupts - 1)
            self.playback.clear()
        elif self.interrupts:
            # An old reply can still be in flight before our interruption marker.
            return
        elif isinstance(data, bytes):
            self.playback.push(data)
        elif data == "turn_done":
            self.awaiting = False
        elif data.startswith("error:"):
            self.playback.clear()
            self.awaiting = False
            print(data, file=sys.stderr)
        else:
            raise ValueError("Unexpected WebSocket message")

    def poll(self):
        for _ in range(32):
            try:
                message = self.ws.recv(timeout=0)
            except TimeoutError:
                break
            self.receive(message)

    def advance(self, pcm, probability):
        onset, payload, submit = self.turns.step(pcm, probability)
        if onset:
            self.playback.clear()
            if self.awaiting:
                self.ws.send("interrupt")
                self.interrupts += 1
                self.awaiting = False
        if payload:
            self.ws.send(payload)
        if submit:
            self.ws.send("turn_end")
            self.awaiting = True


def connect_server(url, token):
    parsed = urlsplit(url)
    if parsed.scheme != "wss" and not (
        parsed.scheme == "ws" and parsed.hostname in ("127.0.0.1", "::1", "localhost")
    ):
        raise ValueError("Use wss:// for remote audio sessions")
    headers = {"Authorization": f"Bearer {token}"} if token else None
    return connect(
        url,
        additional_headers=headers,
        proxy=None,
        close_timeout=2,
        max_size=65536,
        max_queue=32,
    )


def run(args):
    # Keep device initialization out of offline model tests.
    import sounddevice as sd

    playback = Playback()
    capture = Queue(maxsize=8)
    overrun = Event()
    frontend = FrontEnd(not args.no_echo, not args.no_suppression)

    def callback(indata, outdata, frames, timing, status):
        playback.render(outdata[:, 0])
        if status.input_overflow or frames != BLOCK:
            overrun.set()
        try:
            capture.put_nowait((indata[:, 0].copy(), outdata[:, 0].copy()))
        except Full:
            overrun.set()

    with connect_server(args.url, os.environ.get("BLOODSTREAM_TOKEN")) as ws:
        conversation = Conversation(
            ws, playback, Turns(args.threshold, args.quiet_frames)
        )
        with sd.Stream(
            samplerate=DEVICE_RATE,
            blocksize=BLOCK,
            channels=1,
            dtype="float32",
            callback=callback,
        ):
            print("Listening. Press Ctrl-C to stop.", file=sys.stderr)
            try:
                while True:
                    try:
                        mic, played = capture.get(timeout=1)
                    except Empty as exc:
                        raise RuntimeError("Device stopped delivering audio") from exc
                    if overrun.is_set():
                        raise RuntimeError(
                            "Microphone overrun, please restart the client"
                        )
                    conversation.poll()
                    conversation.advance(*frontend.process(mic, played))
            except KeyboardInterrupt:
                playback.clear()
                ws.send("cancel")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="ws://127.0.0.1:8765/")
    parser.add_argument(
        "--threshold", type=float, default=0.5, help="Silero onset probability"
    )
    parser.add_argument(
        "--quiet-frames", type=int, default=16, help="32 ms frames before turn_end"
    )
    parser.add_argument(
        "--no-echo", action="store_true", help="Disable adaptive echo cancellation"
    )
    parser.add_argument(
        "--no-suppression", action="store_true", help="Disable noise suppression"
    )
    args = parser.parse_args()
    if not 0 < args.threshold < 1 or not 1 <= args.quiet_frames <= 125:
        parser.error("threshold must be in (0, 1), quiet-frames in [1, 125]")
    run(args)


if __name__ == "__main__":
    main()
