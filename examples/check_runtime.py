"""Exercise two agents on one dispatcher with a loopback-only provider."""

import json
import subprocess
from contextlib import contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread

from check_flows import ANSWER, BINARY, QUESTION, invoke
from websockets.sync.client import connect

PRICE = "The price is 2.50 dollars."
PCM = b"ab" * 480
UTTERANCES = ("hold", "afternoon", "morning", "yes", "incomplete", "price")


def audio(text):
    return f"fixture:{text}".encode().ljust(640, b"\0")


def chat(reply):
    message = {"role": "assistant", "content": None}
    if isinstance(reply, str):
        message["content"] = reply
        reason = "stop"
    else:
        message["tool_calls"] = [reply]
        reason = "tool_calls"
    return json.dumps(
        {"choices": [{"message": message, "finish_reason": reason}]}
    ).encode()


class Provider(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_body(self, data, media):
        self.send_response(200)
        self.send_header("Content-Type", media)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def events(self, *events):
        body = "".join(f"data: {json.dumps(event)}\n\n" for event in events)
        self.send_body((body + "data: [DONE]\n\n").encode(), "text/event-stream")

    def plain(self, messages):
        # An incomplete response must never enter the next request's history.
        assert len(messages) == 2, messages
        text = messages[-1]["content"]
        assert text in ("price", "incomplete")
        complete = text == "price"
        pieces = ["The price is 2.", "50 dollars."] if complete else ["cut off"]
        self.events(
            *({"choices": [{"delta": {"content": piece}}]} for piece in pieces),
            {
                "choices": [
                    {"delta": {}, "finish_reason": "stop" if complete else "length"}
                ]
            },
        )

    def booking(self, request):
        messages = request["messages"]
        users = [m["content"] for m in messages if m["role"] == "user"]
        last = messages[-1]
        tools = [tool["function"]["name"] for tool in request.get("tools", [])]
        if last["role"] == "user":
            if users == ["morning", "yes"]:
                assert messages[-2]["content"] == QUESTION
                assert tools == ["confirm_booking"]
                return invoke("confirm", "confirm_booking", '{"confirmed":true}')
            # Both aborted turns must leave the initial node untouched.
            assert len(messages) == 2 and tools == ["choose_slot"], messages
            if users == ["hold"]:
                return self.block("cancel")
            assert users in (["afternoon"], ["morning"])
            return invoke("choose", "choose_slot", json.dumps({"slot": users[0]}))
        assert last["role"] == "tool" and not tools
        if users == ["afternoon"]:
            # Wait on the *second* completion, after a tentative transition.
            assert last["content"] == "Confirm the afternoon appointment?"
            return self.block("timeout")
        expected = QUESTION if users == ["morning"] else ANSWER
        assert last["content"] == expected
        return expected

    def block(self, mode):
        started, release = self.server.gates[mode]
        started.set()
        assert release.wait(8), f"dispatcher blocked on {mode}"
        return "Obsolete reply"

    def do_POST(self):
        try:
            assert self.headers["Authorization"] == "Bearer dummy"
            body = self.rfile.read(int(self.headers["Content-Length"]))
            if self.path == "/v1/audio/transcriptions":
                (text,) = [item for item in UTTERANCES if audio(item) in body]
                self.events({"type": "transcript.text.done", "text": text})
                return
            request = json.loads(body)
            if self.path == "/v1/audio/speech":
                self.server.spoken.append(request["input"])
                self.send_body(PCM, "audio/pcm")
                return
            assert self.path == "/v1/chat/completions"
            if request.get("stream"):
                self.plain(request["messages"])
            else:
                reply = self.booking(request)
                # A cancelled HTTP request may already have lost its peer.
                with suppress(BrokenPipeError, ConnectionResetError):
                    self.send_body(chat(reply), "application/json")
        except Exception as exc:  # noqa: BLE001 - surface fixture errors on the test thread
            self.server.errors.append(exc)
            self.close_connection = True


@contextmanager
def dispatcher(http):
    env = {
        "BLOODSTREAM_PORT": "0",
        "BLOODSTREAM_TURN_TIMEOUT_MS": "2500",
        "OPENAI_BASE_URL": f"http://127.0.0.1:{http.server_port}/v1",
        "OPENAI_API_KEY": "dummy",
        "OPENAI_STREAM_STT_MODEL": "fixture-stt",
        "NO_PROXY": "127.0.0.1",
    }
    with subprocess.Popen(
        [BINARY, "stream-openai", "--serve"], env=env, stdout=subprocess.PIPE, text=True
    ) as proc:
        try:
            yield proc.stdout.readline().split()[-1]
        finally:
            for _, release in http.gates.values():
                release.set()
            proc.terminate()


def submit(ws, text):
    ws.send(audio(text))
    ws.send("turn_end")


def collect(ws, expected="turn_done", node=None):
    samples = bytearray()
    events = []
    while True:
        frame = ws.recv(timeout=5)
        if isinstance(frame, bytes):
            samples.extend(frame)
        elif frame == expected:
            break
        else:
            assert frame.startswith("{"), (expected, frame)
            events.append(json.loads(frame))
    transitions = [e for e in events if e["type"] == "flow-node"]
    assert transitions == (
        [{"type": "flow-node", "node": node, "ended": node == "booked"}] if node else []
    ), events
    reports = [e["data"] for e in events if e["type"] == "metrics"]
    if expected != "turn_done":
        assert not reports and not samples, events
        return
    assert samples == PCM
    (metrics,) = reports
    assert metrics["active_tasks"] == 0
    assert metrics["tool_calls"] == (1 if node else 0)
    return metrics


def check(http, url):
    with (
        connect(url + "/booking/events", proxy=None, close_timeout=1) as flow,
        connect(url + "/events", proxy=None, close_timeout=1) as plain,
    ):
        submit(flow, "hold")
        started, release = http.gates["cancel"]
        assert started.wait(3)
        submit(plain, "incomplete")
        collect(plain, "error: incomplete chat completion")
        submit(plain, "price")
        plain_metrics = collect(plain)
        assert http.spoken == [PRICE], http.spoken
        flow.send("interrupt")
        collect(flow, "interrupted")
        release.set()

        submit(flow, "afternoon")
        started, release = http.gates["timeout"]
        assert started.wait(3)
        collect(flow, "error: turn timeout")
        release.set()

        submit(flow, "morning")
        offer = collect(flow, node="confirm")
        assert offer["session_id"] != plain_metrics["session_id"]
        assert offer["turn"] == 1 and offer["cancelled_tasks"] >= 2
        submit(flow, "yes")
        booked = collect(flow, node="booked")
        assert booked["session_id"] == offer["session_id"]
        assert booked["generation"] > offer["generation"] and booked["turn"] == 2
        assert http.spoken == [PRICE, QUESTION, ANSWER], http.spoken


if __name__ == "__main__":
    with ThreadingHTTPServer(("127.0.0.1", 0), Provider) as http:
        http.gates = {name: (Event(), Event()) for name in ("cancel", "timeout")}
        http.errors = []
        http.spoken = []
        thread = Thread(target=http.serve_forever, daemon=True)
        thread.start()
        try:
            with dispatcher(http) as url:
                check(http, url)
        finally:
            http.shutdown()
            thread.join()
            if http.errors:
                raise AssertionError("fixture request failed") from http.errors[0]
    print(
        "Concurrent Flow routing, interruption, timeout rollback and streaming passed"
    )
