"""Run with uv run --with 'websockets>=15' python examples/check_streaming.py.

All inference endpoints are local fixtures. The test never reads .env or opens devices.
"""

import json
import os
import subprocess
from contextlib import contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Thread

from websockets.exceptions import ConnectionClosedOK
from websockets.sync.client import connect

ROOT = Path(__file__).resolve().parents[1]
PCM = b"\x00\x10" * 320
# Unique samples over twice the native receive buffer. Any duplication, drop,
# or reordering during pause/resume will change the delivered bytes.
LARGE_PCM = b"".join(i.to_bytes(2, "little") for i in range(65536)) + b"xy"
fragment_release = Event()
first_heard = Event()
stalled = Event()
cancelled = Event()
long_input = Event()
barge_in = Event()
interrupted = Event()
chat_requests = []


@contextmanager
def client(*args, path=""):
    env = dict(os.environ, BLOODSTREAM_PORT="0", OPENAI_API_KEY="dummy",
               OPENAI_STREAM_STT_MODEL="fixture-stt", NO_PROXY="127.0.0.1",
               no_proxy="127.0.0.1", OPENAI_BASE_URL=f"http://127.0.0.1:{http.server_port}/v1")
    with subprocess.Popen([ROOT / "bloodstream", *args], stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, env=env) as proc:
        try:
            line = proc.stdout.readline()
            assert line.startswith("Listening on ws://127.0.0.1:")
            with connect(line.split()[-1] + path, proxy=None, close_timeout=2) as ws:
                yield ws
                ws.send("end")
                try:
                    ws.recv(timeout=2)
                except ConnectionClosedOK:
                    pass
                else:
                    raise AssertionError("unexpected audio after turn")
            assert proc.wait(timeout=3) == 0
            report = proc.stderr.read()
            print(report, end="")
            assert "first_audio_ms=" in report and "total_ms=" in report
        finally:
            if proc.poll() is None:
                proc.kill()


def collect(ws):
    data = bytearray()
    while True:
        frame = ws.recv(timeout=3)
        if frame == "turn_done":
            return bytes(data)
        assert isinstance(frame, bytes) and 0 < len(frame) <= 960, frame
        data.extend(frame)


class Provider(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def event(self, value):
        data = json.dumps(value) if isinstance(value, dict) else value
        self.wfile.write(f"data: {data}\n\n".encode())

    def do_POST(self):
        assert self.headers["Authorization"] == "Bearer dummy"
        body = self.rfile.read(int(self.headers["Content-Length"]))
        speech = self.path == "/v1/audio/speech"
        if b"RATE_LIMIT" in body:
            self.send_error(429)
            return
        self.send_response(200)
        self.send_header("Content-Type", "audio/pcm" if speech else "text/event-stream")
        self.end_headers()
        if self.path == "/v1/audio/transcriptions":
            assert b'name="stream"' in body and b"true" in body and b"fixture-stt" in body
            assert b"audio.wav" in body and b"RIFF" in body
            if b"STALL" in body:
                stalled.set()
                cancelled.wait(5)
                return
            if b"FRAGMENT" in body:
                # Split an SSE message inside a multibyte character. Do not
                # supply the rest until the client sees the preceding event.
                self.wfile.write(
                    b'data: {"type":"transcript.text.delta","delta":"caf"}\n\n'
                    b'data: {"type":"transcript.text.done","text":"caf\xc3'
                )
                assert fragment_release.wait(5)
                self.wfile.write(b'\xa9"}\n\n')
                return
            if len(body) > 128000:
                long_input.set()
            self.event({"type": "transcript.text.delta", "delta": "hel"})
            self.event({"type": "transcript.text.done", "text": "hello"})
        elif self.path == "/v1/chat/completions":
            req = json.loads(body)
            assert req["stream"]
            if req["messages"][-1]["content"] == "café":
                self.wfile.write(
                    b'data: {"choices":[{"delta":{"content":"Large."}}]}\n\n'
                    b'data: [DONE]\n\n'
                )
                return
            chat_requests.append(req["messages"])
            self.event({"choices": [{"delta": {"content": "First."}}]})
            # A buffering implementation deadlocks here. Require audible data
            # before releasing the remaining language-model and speech bytes.
            assert first_heard.wait(5)
            self.event({"choices": [{"delta": {"content": " Second."}}]})
            self.event("[DONE]")
        else:
            assert speech
            text = json.loads(body)["input"].strip()
            if text == "Large.":
                with suppress(BrokenPipeError, ConnectionResetError):
                    self.wfile.write(LARGE_PCM)
            elif text == "First.":
                hold = barge_in.is_set()
                self.wfile.write(b"ab" * 480)
                if hold:
                    assert interrupted.wait(5)
                    return
                assert first_heard.wait(5)
                self.wfile.write(b"cd" * 480)
            else:
                assert text == "Second."
                self.wfile.write(b"ef" * 50)


def check_backpressure(ws):
    for cancel in (True, False):
        fragment_release.clear()
        ws.send(b"FRAGMENT")
        ws.send("turn_end")
        partial = json.loads(ws.recv(timeout=3))
        assert partial == {"type": "user-transcription", "text": "caf", "final": False}
        fragment_release.set()
        final = json.loads(ws.recv(timeout=3))
        assert final == {"type": "user-transcription", "text": "café", "final": True}
        output = bytearray()
        reports = []
        while (frame := ws.recv(timeout=3)) != "turn_done":
            if isinstance(frame, bytes):
                if cancel and not output:
                    ws.send("interrupt")
                output.extend(frame)
            elif frame == "interrupted":
                assert cancel
                break
            else:
                event = json.loads(frame)
                if event["type"] == "metrics":
                    reports.append(event["data"])
        if cancel:
            assert 0 < len(output) < len(LARGE_PCM) and not reports
        else:
            assert output == LARGE_PCM
            (report,) = reports
            assert report["turn"] == 1 and report["interrupted"] == 1
            assert report["active_tasks"] == 0 and report["pcm_bytes"] == len(output)


with ThreadingHTTPServer(("127.0.0.1", 0), Provider) as http:
    Thread(target=http.serve_forever, daemon=True).start()
    with client("stream-mock", "--vad") as ws:
        for _ in range(2):
            for _ in range(8):
                ws.send(PCM)
            for _ in range(26):
                ws.send(bytes(640))
            assert len(collect(ws)) == 11520
    with client("stream-openai", "--vad") as ws:
        # Let the first reply begin, then speak over it. The interrupted
        # exchange must never appear in the next provider request.
        first_heard.set()
        barge_in.set()
        for turn in range(2):
            for _ in range(6):
                ws.send(PCM)
            for _ in range(25):
                ws.send(bytes(640))
            if turn == 0:
                assert ws.recv(timeout=2) == b"ab" * 480
                barge_in.clear()
        while (item := ws.recv(timeout=2)) != "interrupted":
            assert isinstance(item, bytes)
        interrupted.set()
        assert collect(ws) == b"ab" * 480 + b"cd" * 480 + b"ef" * 50
        assert len(chat_requests) == 2 and chat_requests[0] == chat_requests[1]
        chat_requests.clear()
        first_heard.clear()
    with client("stream-mock") as ws:
        ws.send(PCM)
        ws.send("turn_end")
        assert len(ws.recv(timeout=2)) == 960
        ws.send("interrupt")
        while (item := ws.recv(timeout=2)) != "interrupted":
            assert isinstance(item, bytes)
        ws.send(PCM)
        ws.send("turn_end")
        assert len(collect(ws)) == 11520
    with client("stream-openai") as ws:
        ws.send(b"RATE_LIMIT")
        ws.send("turn_end")
        assert ws.recv(timeout=2) == "error: rate limited"
        ws.send(b"STALL!")
        ws.send("turn_end")
        assert stalled.wait(2)
        ws.send("interrupt")
        assert ws.recv(timeout=2) == "interrupted"
        cancelled.set()
        ws.send(PCM * 250)
        assert long_input.wait(2), "recognition did not start during capture"
        ws.send("turn_end")
        assert ws.recv(timeout=3) == b"ab" * 480
        first_heard.set()
        assert collect(ws) == b"cd" * 480 + b"ef" * 50
        ws.send(PCM)
        ws.send("turn_end")
        assert collect(ws) == b"ab" * 480 + b"cd" * 480 + b"ef" * 50
        assert len(chat_requests) == 2
        assert [m["content"] for m in chat_requests[1][1:]] == [
            "hello hello", "First. Second.", "hello"]
    # The opt-in metadata stream must not delay playback until the LLM completes.
    with client("stream-openai", "--vad", path="/events") as ws:
        first_heard.clear()
        for _ in range(6):
            ws.send(PCM)
        for _ in range(26):
            ws.send(bytes(640))
        events = []
        reply = bytearray()
        while (frame := ws.recv(timeout=3)) != "turn_done":
            if isinstance(frame, bytes):
                reply.extend(frame)
                if not first_heard.is_set():
                    assert events[-1] == {"type": "bot-llm-text", "text": "First."}
                    first_heard.set()
            else:
                events.append(json.loads(frame))
        assert reply == b"ab" * 480 + b"cd" * 480 + b"ef" * 50
        assert [e["type"] for e in events] == [
            "user-started-speaking", "user-stopped-speaking",
            "user-transcription", "user-transcription", "bot-llm-started",
            "bot-llm-text", "bot-llm-text", "bot-llm-stopped", "metrics",
        ], events
        assert events[2] == {"type": "user-transcription", "text": "hel", "final": False}
        assert events[3] == {"type": "user-transcription", "text": "hello", "final": True}
        assert events[6]["text"] == " Second."
        assert events[-1]["data"]["pcm_bytes"] == len(reply)
    with client("stream-openai", path="/events") as ws:
        check_backpressure(ws)
    http.shutdown()
print("VAD, barge-in, cancellation, fragmented SSE, backpressure and history passed")
