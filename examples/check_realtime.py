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


def audio(ws, rid, count, *, item=None, index=0):
    send(
        ws,
        "response.output_audio.delta",
        response_id=rid,
        item_id=item or "item-" + rid,
        content_index=index,
        delta=base64.b64encode(b"\x05\x03" * count).decode(),
    )


def truncation(ws, item, index=0):
    while True:
        msg = receive(ws)
        if msg["type"] != "input_audio_buffer.append":
            break
    assert msg["type"] == "conversation.item.truncate", msg["type"]
    assert msg["item_id"] == item and msg["content_index"] == index
    return msg["audio_end_ms"]


def conversation(ws):
    assert len(append(ws)) == 960
    send(ws, "response.created", response={"id": "a"})
    audio(ws, "a", 48000)
    send(ws, "input_audio_buffer.speech_started")
    audio(ws, "a", 500)
    send(ws, "response.done", response={"id": "a", "status": "cancelled"})
    assert 0 <= truncation(ws, "item-a") < 2000
    finish_two_turns(ws)


def interruption_order(ws):
    # Let the simulated speaker drain 20 ms. Later audio must be cut at
    # this frozen offset even though no backlog existed at speech onset.
    append(ws)
    send(ws, "response.created", response={"id": "heard"})
    audio(ws, "heard", 480)
    for _ in range(3):
        append(ws)
    send(ws, "input_audio_buffer.speech_started")
    send(ws, "response.created", response={"id": "next"})
    audio(ws, "heard", 480)
    audio(ws, "heard", 480)
    audio(ws, "heard", 480, index=1)
    audio(ws, "heard", 480, item="late-item")
    send(ws, "response.done", response={"id": "heard", "status": "cancelled"})
    assert truncation(ws, "item-heard") == 20
    assert truncation(ws, "item-heard", 1) == 0
    assert truncation(ws, "late-item") == 0

    # Cancellation can reach the client before speech_started. Cut the
    # unheard backlog once, then ensure the next turn still completes.
    audio(ws, "next", 48000)
    send(ws, "response.done", response={"id": "next", "status": "cancelled"})
    send(ws, "input_audio_buffer.speech_started")
    assert 0 <= truncation(ws, "item-next") < 2000
    for _ in range(3):
        append(ws)
    finish_two_turns(ws)


def finish_two_turns(ws):
    for rid in ["b", "c"]:
        send(ws, "response.created", response={"id": rid})
        # A single response may span several output items or content parts.
        audio(ws, rid, 128)
        audio(ws, rid, 128)
        if rid == "b":
            audio(ws, rid, 256, item="second-item")
        else:
            audio(ws, rid, 256, index=1)
        send(ws, "response.done", response={"id": rid, "status": "completed"})
        if rid == "b":
            for _ in range(3):
                append(ws)


def speaker(ws):
    # The simulated mic emits six loud frames each second. Keep the reply
    # active for more than one cycle, as if the mic picked up its playback.
    assert any(append(ws))
    send(ws, "response.created", response={"id": "speaker"})
    audio(ws, "speaker", 512)
    for _ in range(3):  # allow already-sent mic frames to reach the fixture
        append(ws)
    for _ in range(51):
        assert append(ws) == bytes(960), "speaker feedback reached server VAD"
    send(ws, "response.done", response={"id": "speaker", "status": "completed"})
    for _ in range(12):
        assert append(ws) == bytes(960), "room echo reached server VAD"
    assert any(any(append(ws)) for _ in range(55)), "mic never reopened"
    send(ws, "response.created", response={"id": "next"})
    audio(ws, "next", 512)
    send(ws, "response.done", response={"id": "next", "status": "completed"})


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
            elif case == "speaker":
                speaker(ws)
            elif case == "interruption_order":
                interruption_order(ws)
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
            command = [ROOT / "bloodstream", mode, "--simulate"]
            if case in ("conversation", "interruption_order"):
                command.append("--headphones")
            result = subprocess.run(
                command,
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
    for scenario in ("speaker", "conversation", "interruption_order", "transcript", "error"):
        check(scenario)
