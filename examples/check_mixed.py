"""Run concurrent chat and booking sessions on a single offline dispatcher."""

import asyncio
import json
import os
import struct
from pathlib import Path

from websockets.asyncio.client import connect

BINARY = Path(__file__).resolve().parents[1] / "bloodstream"
CLIENTS = 64
PERIOD = [12 - abs((i + 12) % 48 - 24) for i in range(48)]
PACKET = struct.pack("<48h", *(level * 128 for level in PERIOD)) * 10


async def exchange(ws, index, turn, booking):
    await ws.send(bytes([index, turn]) * 320)
    await ws.send("turn_end")
    events, frames = [], []
    async with asyncio.timeout(5):
        while (message := await ws.recv()) != "turn_done":
            if isinstance(message, bytes):
                frames.append(message)
            else:
                events.append(json.loads(message))
    assert frames == [PACKET] * 12, (index, turn, len(frames), events)
    (metrics,) = [event["data"] for event in events if event["type"] == "metrics"]
    assert metrics["turn"] == metrics["generation"] == turn, metrics
    assert metrics["pcm_bytes"] == 11520, metrics
    for field in ("active_tasks", "cancelled_tasks", "stale_events"):
        assert metrics[field] == 0, metrics
    assert metrics["tool_calls"] == int(booking), metrics
    nodes = [event for event in events if event["type"] == "flow-node"]
    expected_nodes = []
    expected_user, expected_text = "Hello", "Hello from Bloodstream."
    if booking:
        node = "confirm" if turn == 1 else "booked"
        expected_nodes.append({"type": "flow-node", "node": node, "ended": turn == 2})
        expected_user = "morning" if turn == 1 else "yes"
        expected_text = (
            "Confirm the morning appointment?"
            if turn == 1
            else "Morning appointment booked."
        )
    assert nodes == expected_nodes, events
    transcripts = [
        e["text"] for e in events if e["type"] == "user-transcription" and e["final"]
    ]
    reply = "".join(e["text"] for e in events if e["type"] == "bot-llm-text")
    assert transcripts == [expected_user] and reply == expected_text, events
    return metrics["session_id"]


async def client(url, index, gate):
    booking = bool(index % 2)
    path = "/booking/events" if booking else "/events"
    async with connect(url + path, proxy=None, open_timeout=5, close_timeout=3) as ws:
        await gate.wait()
        session = await exchange(ws, index, 1, booking)
        await gate.wait()
        assert session > 0
        second = await exchange(ws, index, 2, booking)
        assert session == second, (index, session, second)
        return session


async def main():
    server = await asyncio.create_subprocess_exec(
        str(BINARY),
        "stream-mock",
        "--serve",
        env={
            "PATH": os.environ["PATH"],
            "BLOODSTREAM_PORT": "0",
            "BLOODSTREAM_MAX_SESSIONS": str(CLIENTS),
        },
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        async with asyncio.timeout(20):
            url = (await server.stdout.readline()).decode().split()[-1]
            assert url.startswith("ws://127.0.0.1:")
            gate = asyncio.Barrier(CLIENTS)
            async with asyncio.TaskGroup() as group:
                clients = [
                    group.create_task(client(url, i, gate)) for i in range(CLIENTS)
                ]
            assert len({task.result() for task in clients}) == CLIENTS
        print(f"Verified two synchronized turns across {CLIENTS} mixed sessions")
    finally:
        if server.returncode is None:
            server.terminate()
        await server.wait()


if __name__ == "__main__":
    asyncio.run(main())
