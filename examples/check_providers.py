"""After blood build, run uv run --with 'websockets>=15' python examples/check_providers.py.

All four provider endpoints run on loopback. The child receives only fixture settings.
"""

import json
import socket
import subprocess
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Thread

from websockets.sync.client import connect

BINARY = Path(__file__).resolve().parents[1] / "bloodstream"
INPUT = b"\x00\x10" * 320
OUTPUT = b"\x34\x12" * 1000
heard = Event()


class Provider(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, data, media="application/json"):
        self.send_response(200)
        self.send_header("Content-Type", media)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.server.streaming and data == OUTPUT:
            self.wfile.write(data[:961])
            # PCM is available before the HTTP body is complete.
            assert heard.wait(4)
            data = data[961:]
        self.wfile.write(data)

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        auth = self.headers["Authorization"]
        xi_key = self.headers["xi-api-key"]
        if self.path == "/v1/listen?model=nova-3&smart_format=true":
            assert self.headers["Content-Type"] == "audio/wav"
            assert auth == "Token dummy-deepgram" and xi_key is None
            assert body.startswith(b"RIFF") and body[8:12] == b"WAVE"
            if b"RATE_LIMIT" in body:
                self.server.limited += 1
                self.send_error(429)
                return
            assert body[44:] == INPUT
            self.reply(
                b'{"results":{"channels":[{"alternatives":[{"transcript":"hello"}]}]}}'
            )
            return

        assert self.headers["Content-Type"] == "application/json"
        req = json.loads(body)
        if self.path == "/v1/chat/completions":
            assert auth == "Bearer dummy-openai" and xi_key is None
            assert req["messages"][-1] == {"role": "user", "content": "hello"}
            assert req.get("stream", False) == self.server.streaming
            if self.server.streaming:
                self.reply(
                    b'data: {"choices":[{"delta":{"content":"Hi!"}}]}\n\ndata: [DONE]\n\n',
                    "text/event-stream",
                )
            else:
                self.reply(b'{"choices":[{"message":{"content":"Hi!"}}]}')
            return

        if self.server.tts == "cartesia":
            assert self.path == "/tts/bytes"
            assert auth == "Bearer dummy-cartesia" and xi_key is None
            assert self.headers["Cartesia-Version"] == "2026-08-14"
            assert req == {
                "transcript": "Hi!",
                "model_id": "sonic-3.6",
                "voice": "test-voice",
                "output_format": {
                    "container": "raw",
                    "encoding": "pcm_s16le",
                    "sample_rate": 24000,
                },
            }
        else:
            assert (
                self.path
                == "/v1/text-to-speech/test-voice/stream?output_format=pcm_24000"
            )
            assert auth is None and xi_key == "dummy-elevenlabs"
            assert req == {"text": "Hi!", "model_id": "eleven_flash_v2_5"}
        if self.server.bad_mime:
            self.reply(b'{"error":"do not play"}')
        else:
            self.reply(OUTPUT, "application/octet-stream")


@contextmanager
def session(mode, env):
    with subprocess.Popen(
        [BINARY, mode], env=env, stdout=subprocess.PIPE, text=True
    ) as proc:
        try:
            line = proc.stdout.readline()
            assert line.startswith("Listening on ws://127.0.0.1:"), line
            with connect(line.split()[-1], proxy=None, close_timeout=2) as client:
                yield client
                client.send("end")
            assert proc.wait(timeout=4) == 0
        finally:
            if proc.poll() is None:
                proc.kill()


def exercise(server, mode, tts):
    server.streaming = mode == "stream-openai"
    server.tts = tts
    server.limited = 0
    server.bad_mime = True
    heard.clear()
    base = f"http://127.0.0.1:{server.server_port}"
    env = {
        "BLOODSTREAM_PORT": "0",
        "BLOODSTREAM_STT": "deepgram",
        "BLOODSTREAM_TTS": tts,
        "OPENAI_API_KEY": "dummy-openai",
        "OPENAI_BASE_URL": base + "/v1",
        "DEEPGRAM_API_KEY": "dummy-deepgram",
        "DEEPGRAM_BASE_URL": base + "/v1",
    }
    env[tts.upper() + "_BASE_URL"] = base if tts == "cartesia" else base + "/v1"
    env[tts.upper() + "_VOICE_ID"] = "test-voice"
    env[tts.upper() + "_API_KEY"] = "dummy-" + tts
    with session(mode, env) as ws:
        ws.send(b"RATE_LIMIT")
        ws.send("turn_end")
        assert ws.recv(timeout=3) == "error: rate limited"
        assert server.limited == 1, "a rejected POST must not be replayed"
        ws.send(INPUT)
        ws.send("turn_end")
        assert ws.recv(timeout=3) == "error: unexpected speech content type"
        server.bad_mime = False
        ws.send(INPUT)
        ws.send("turn_end")
        output = bytearray()
        while (frame := ws.recv(timeout=3)) != "turn_done":
            assert (
                isinstance(frame, bytes) and len(frame) > 0 and len(frame) % 2 == 0
            ), frame
            heard.set()
            output.extend(frame)
        assert output == OUTPUT
    print(f"{mode} Deepgram → OpenAI → {tts} passed")


def check_connection_failure(mode):
    # Release a loopback port to simulate a refused connection.
    with socket.socket() as unavailable:
        unavailable.bind(("127.0.0.1", 0))
        env = {
            "BLOODSTREAM_PORT": "0",
            "OPENAI_API_KEY": "dummy",
            "BLOODSTREAM_STT": "deepgram",
            "DEEPGRAM_API_KEY": "dummy",
            "DEEPGRAM_BASE_URL": f"http://127.0.0.1:{unavailable.getsockname()[1]}/v1",
        }
        unavailable.close()
        with session(mode, env) as ws:
            start = time.monotonic()
            ws.send(INPUT)
            ws.send("turn_end")
            assert ws.recv(timeout=3) == "error: provider request failed (-7)"
            assert time.monotonic() - start >= 0.19, "missing retry delay"


if __name__ == "__main__":
    for key, value in (("BLOODSTREAM_STT", "unknown"), ("BLOODSTREAM_TTS", "cartesia")):
        bad = subprocess.run(
            [BINARY, "stream-openai"],
            timeout=3,
            capture_output=True,
            check=False,
            env={key: value, "OPENAI_API_KEY": "dummy-openai"},
        )
        assert bad.returncode != 0 and b"dummy-openai" not in bad.stderr
    with ThreadingHTTPServer(("127.0.0.1", 0), Provider) as fixture:
        Thread(target=fixture.serve_forever, daemon=True).start()
        try:
            for mode in ("stream-openai", "openai"):
                check_connection_failure(mode)
                for tts in ("elevenlabs", "cartesia"):
                    exercise(fixture, mode, tts)
        finally:
            fixture.shutdown()
