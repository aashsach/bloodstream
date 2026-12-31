"""Exercise both Realtime modes using synthetic PCM and a local WebSocket server."""

import base64
import json
import os
import subprocess
import threading
from contextlib import suppress
from pathlib import Path

from websockets.exceptions import ConnectionClosedError
from websockets.sync.server import serve

ROOT = Path(__file__).resolve().parents[1]


def receive(ws):
    return json.loads(ws.recv(timeout=4))


def send(ws, kind, **fields):
    msg = json.dumps(dict(type=kind, **fields))
    ws.send([msg[:5], msg[5:]])


def append(ws):
    msg = receive(ws)
    assert msg["type"] == "input_audio_buffer.append", msg["type"]
    return base64.b64decode(msg["audio"], validate=True)


def audio(ws, rid, count):
    send(
        ws,
        "response.output_audio.delta",
        response_id=rid,
        item_id="item-" + rid,
        content_index=0,
        delta=base64.b64encode(b"\x05\x03" * count).decode(),
    )


def conversation(ws):
    assert len(append(ws)) == 960
    send(ws, "response.created", response={"id": "a"})
    audio(ws, "a", 48000)
    send(ws, "input_audio_buffer.speech_started")
    audio(ws, "a", 500)
    send(ws, "response.done", response={"id": "a", "status": "cancelled"})
    while True:
        msg = receive(ws)
        if msg["type"] != "input_audio_buffer.append":
            break
    assert msg["type"] == "conversation.item.truncate", msg["type"]
    assert msg["item_id"] == "item-a" and msg["content_index"] == 0
    assert 0 <= msg["audio_end_ms"] < 2000
    for rid in ["b", "c"]:
        send(ws, "response.created", response={"id": rid})
        audio(ws, rid, 512)
        send(ws, "response.done", response={"id": rid, "status": "completed"})
        if rid == "b":
            for _ in range(3):
                append(ws)


def transcript(ws):
    for item in ("one", "two"):
        pcm = append(ws)
        assert len(pcm) >= 3 * 960 and any(pcm)
        for _ in range(28):
            assert len(append(ws)) == 960
        assert receive(ws) == {"type": "input_audio_buffer.commit"}
        send(
            ws,
            "conversation.item.input_audio_transcription.delta",
            item_id=item,
            delta="hello",
        )
    for item in ("two", "one"):
        send(
            ws,
            "conversation.item.input_audio_transcription.completed",
            item_id=item,
            transcript="hello!",
        )


def check(case):
    errors = []
    connections = 0
    transcribe = case == "transcript"

    def handler(ws):
        nonlocal connections
        connections += 1
        try:
            req = ws.request
            assert req.headers["Authorization"] == "Bearer dummy"
            param = "intent=transcription" if transcribe else "model=gpt-realtime-2.1"
            assert req.path == "/v1/realtime?" + param
            send(ws, "session.created")
            msg = receive(ws)
            assert msg["type"] == "session.update"
            session = msg["session"]
            source = session["audio"]["input"]
            assert source["format"] == {"type": "audio/pcm", "rate": 24000}
            if transcribe:
                assert session["type"] == "transcription"
                assert source["transcription"]["model"] == "gpt-live-transcribe"
                assert source["turn_detection"] is None
            else:
                assert session["type"] == "realtime"
                assert session["audio"]["output"]["voice"] == "marin"
                assert session["audio"]["output"]["format"] == source["format"]
                assert source["turn_detection"] == {
                    "type": "semantic_vad",
                    "interrupt_response": True,
                    "create_response": True,
                }
            if case == "error":
                send(ws, "error", error={"message": "private contents"})
                with suppress(ConnectionClosedError):
                    list(ws)
                return
            send(ws, "session.updated")
            if case == "conversation" and connections == 1:
                append(ws)
                ws.close(1011)
                return
            assert ws.ping().wait(3)
            if transcribe:
                transcript(ws)
            else:
                conversation(ws)
            list(ws)
        except Exception as exc:  # noqa: BLE001 - propagate failures from the server thread
            errors.append(exc)

    with serve(handler, "127.0.0.1", 0, compression=None, close_timeout=1) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            mode = "local-transcribe" if transcribe else "local-realtime"
            env = {
                "PATH": os.environ["PATH"],
                "OPENAI_API_KEY": "private key",
                "BLOODSTREAM_MAX_TURNS": "2",
                "OPENAI_REALTIME_VAD": "semantic_vad",
                "BLOODSTREAM_REALTIME_FIXTURE_PORT": str(
                    server.socket.getsockname()[1]
                ),
            }
            result = subprocess.run(
                [ROOT / "bloodstream", mode, "--simulate"],
                env=env,
                capture_output=True,
                check=False,
                timeout=12,
                text=True,
            )
        finally:
            server.shutdown()
            thread.join()
    assert "private" not in result.stderr
    if errors:
        raise AssertionError(result.stderr) from errors[0]
    assert connections == (2 if case == "conversation" else 1), result.stderr
    if case == "error":
        assert result.returncode != 0 and "API error" in result.stderr, result.stderr
    else:
        assert result.returncode == 0, result.stderr
        if transcribe:
            for item in ("one", "two"):
                assert f'delta "{item}" "hello"' in result.stderr, result.stderr
                assert f'final "{item}" "hello!"' in result.stderr
        else:
            assert result.stderr.count("Realtime played 1024 bytes") == 2, result.stderr
    print(case, "passed")


if __name__ == "__main__":
    for scenario in ("conversation", "transcript", "error"):
        check(scenario)
