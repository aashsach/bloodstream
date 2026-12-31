"""Offline native integration test. Build bloodstream before running."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import tempfile
import wave

from websockets.sync.client import connect
from websockets.exceptions import ConnectionClosedOK

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipecat/src/pipecat/frames/protobufs"))
from frames_pb2 import Frame


@contextmanager
def server(*args, base="", raw_url=False):
    env = dict(os.environ, BLOODSTREAM_PORT="0", OPENAI_API_KEY="test",
               OPENAI_BASE_URL=base, NO_PROXY="127.0.0.1", no_proxy="127.0.0.1")
    with subprocess.Popen([ROOT / "bloodstream", *args], stdout=subprocess.PIPE,
                          text=True, env=env) as proc:
        try:
            line = proc.stdout.readline().strip()
            assert line.startswith("Listening on "), line
            url = line.split()[-1]
            if raw_url:
                yield url
            else:
                with connect(url, proxy=None, close_timeout=2) as ws:
                    yield ws
            assert proc.wait(timeout=3) == 0
            try:
                with connect(url, proxy=None, open_timeout=1):
                    raise AssertionError("listener still open")
            except ConnectionRefusedError:
                pass
        finally:
            if proc.poll() is None:
                proc.kill()


def closed(ws):
    try:
        ws.recv(timeout=3)
    except ConnectionClosedOK:
        return
    raise AssertionError("expected clean close")


with tempfile.TemporaryDirectory() as tmp, server("echo", raw_url=True) as url:
    src, dst = Path(tmp) / "in.wav", Path(tmp) / "out.wav"
    with wave.open(str(src), "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", ""))
        wav.writeframes(bytes(2560))
    subprocess.run([sys.executable, ROOT / "examples/turn.py", src, dst, "--echo",
                    "--url", url], check=True, timeout=5)
    assert src.read_bytes() == dst.read_bytes()

with server("echo") as client:
    start = time.monotonic()
    client.send(bytes(2562))
    client.send("end")
    assert [len(client.recv(timeout=2)) for _ in range(3)] == [1280, 1280, 2]
    assert time.monotonic() - start >= .07
    closed(client)

with server("echo", "--protobuf") as client:
    for field, values in [
        ("audio", dict(audio=b"\x12\x34", sample_rate=16000, num_channels=1, pts=7)),
        ("text", dict(text="hello 🐍")),
        ("transcription", dict(text="yes", user_id="u", timestamp="now")),
        ("message", dict(data='{"hello":true}')),
    ]:
        frame = Frame()
        for name, value in values.items():
            setattr(getattr(frame, field), name, value)
        client.send(frame.SerializeToString())
        assert Frame.FromString(client.recv(timeout=2)) == frame

with server("mock") as client:
    client.send(b"\0\0")
    client.send("interrupt")
    client.send("turn_end")
    assert client.recv(timeout=2) == "error: empty turn"
    client.send(bytes(100))
    client.send("turn_end")
    assert client.recv(timeout=2) == client.recv(timeout=2) == bytes(1920)
    assert client.recv(timeout=2) == "turn_done"
    client.send("cancel")
    closed(client)


with server("stream-mock", "--protobuf", "--vad") as client:
    # VAD runs at 16 kHz. Send tagged 48 kHz input in exact 20 ms blocks.
    for level in [b"\x00\x10"] * 5 + [b"\0\0"] * 25:
        frame = Frame()
        frame.audio.audio = level * 960
        frame.audio.sample_rate = 48000
        frame.audio.num_channels = 1
        client.send(frame.SerializeToString())
    for _ in range(12):
        clip = Frame.FromString(client.recv(timeout=2)).audio
        assert clip.sample_rate == 24000 and clip.num_channels == 1
        assert len(clip.audio) == 960
    assert client.recv(timeout=2) == "turn_done"


class Provider(BaseHTTPRequestHandler):
    def do_POST(self):
        assert self.headers["Authorization"] == "Bearer test"
        body = self.rfile.read(int(self.headers["Content-Length"]))
        if self.path == "/v1/audio/transcriptions":
            assert b"audio.wav" in body and b"RIFF" in body and b"WAVE" in body
            assert b'name="model"' in body and b"\x12\x34" in body
            if self.server.reject:
                self.server.reject = False
                self.send_error(429)
                return
            result = b'{"text":"hello"}'
        elif self.path == "/v1/chat/completions":
            messages = json.loads(body)["messages"]
            assert messages[-1] == {"role": "user", "content": "hello"}
            assert len(messages) == 1 + self.server.turn * 2
            result = b'{"choices":[{"message":{"content":"hi"}}]}'
        else:
            assert self.path == "/v1/audio/speech"
            req = json.loads(body)
            assert req["input"] == "hi" and req["response_format"] == "pcm"
            self.server.turn += 1
            result = b"\x34\x12"
        self.send_response(200)
        self.send_header("Content-Length", str(len(result)))
        self.end_headers()
        self.wfile.write(result)


with HTTPServer(("127.0.0.1", 0), Provider) as http:
    http.turn = 0
    http.reject = True
    threading.Thread(target=http.serve_forever, daemon=True).start()
    with server("openai", base=f"http://127.0.0.1:{http.server_port}/v1") as client:
        client.send(b"\x12\x34")
        client.send("turn_end")
        assert client.recv(timeout=4) == "error: rate limited"
        for _ in range(2):
            client.send(b"\x12\x34")
            client.send("turn_end")
            assert client.recv(timeout=4) == b"\x34\x12"
            assert client.recv(timeout=2) == "turn_done"
    assert http.turn == 2
    http.shutdown()
print("Loopback checks passed")
