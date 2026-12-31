"""Run python examples/check_flows.py after blood build. Uses only local fixtures."""

import json
import subprocess
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

BINARY = Path(__file__).resolve().parents[1] / "bloodstream"
QUESTION = "Confirm the morning appointment?"
ANSWER = "Morning appointment booked."


def invoke(call_id, name, arguments):
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": arguments},
    }


class Completion(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.requests.append((self.path, self.headers, json.loads(body)))
        if not self.server.replies:
            self.send_error(400)
            return
        reply = self.server.replies.pop(0)
        message = {"role": "assistant", "content": None}
        if isinstance(reply, str):
            message["content"] = reply
            reason = "stop"
        else:
            message["tool_calls"] = [reply]
            reason = "tool_calls"
        choice = {"message": message, "finish_reason": reason}
        data = json.dumps({"choices": [choice]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def run(*replies, success):
    with HTTPServer(("127.0.0.1", 0), Completion) as server:
        server.requests = []
        server.replies = list(replies)
        thread = Thread(target=server.serve_forever, args=(0.05,))
        thread.start()
        try:
            proc = subprocess.run(
                [BINARY, "flow-openai", "morning", "yes"],
                check=False,
                env={
                    "OPENAI_BASE_URL": f"http://127.0.0.1:{server.server_port}/v1",
                    "OPENAI_API_KEY": "fixture-key",
                    "OPENAI_LLM_MODEL": "fixture-model",
                    # Text flows must never require audio credentials.
                    "BLOODSTREAM_STT": "deepgram",
                    "BLOODSTREAM_TTS": "cartesia",
                },
                text=True,
                capture_output=True,
                timeout=10,
            )
        finally:
            server.shutdown()
            thread.join()
    assert proc.returncode == 0 if success else proc.returncode > 0, proc
    assert len(server.requests) == len(replies), proc
    for path, headers, body in server.requests:
        assert path == "/v1/chat/completions"
        assert headers["Authorization"] == "Bearer fixture-key"
        assert body["model"] == "fixture-model"
        assert body["messages"][0]["role"] == "system"
    if success:
        assert proc.stdout.splitlines() == [
            f"[confirm] {QUESTION}",
            f"[booked] {ANSWER}",
        ]
    else:
        assert "[booked]" not in proc.stdout
    return [body for _, _, body in server.requests]


def check():
    choose = invoke("a", "choose_slot", '{"slot":"morning"}')
    confirm = invoke("b", "confirm_booking", '{"confirmed":true}')
    first, second, third, last = run(choose, QUESTION, confirm, ANSWER, success=True)
    for body, name, field in (
        (first, "choose_slot", "slot"),
        (third, "confirm_booking", "confirmed"),
    ):
        assert body["parallel_tool_calls"] is False
        (tool,) = body["tools"]
        assert tool["type"] == "function"
        assert tool["function"]["name"] == name
        assert tool["function"]["parameters"]["required"] == [field]
    for body in (second, last):
        assert "tools" not in body and "parallel_tool_calls" not in body
    assert first["messages"][0] != second["messages"][0] != last["messages"][0]
    assert first["messages"][1:] == [{"role": "user", "content": "morning"}]
    assert second["messages"][1:] == first["messages"][1:] + [
        {"role": "assistant", "content": None, "tool_calls": [choose]},
        {"role": "tool", "content": QUESTION, "tool_call_id": "a"},
    ]
    assert third["messages"][1:] == second["messages"][1:] + [
        {"role": "assistant", "content": QUESTION},
        {"role": "user", "content": "yes"},
    ]
    assert last["messages"][1:] == third["messages"][1:] + [
        {"role": "assistant", "content": None, "tool_calls": [confirm]},
        {"role": "tool", "content": ANSWER, "tool_call_id": "b"},
    ]
    # No follow-up request is allowed after malformed or out-of-scope calls.
    run(invoke("a", "choose_slot", "{"), success=False)
    run(confirm, success=False)
    run(choose, confirm, success=False)
    print("Flow chat routing, tool history and rejection checks passed")


if __name__ == "__main__":
    check()
