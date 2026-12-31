"""One full-duplex connection per call to a Bloodstream stream-* --vad server."""

import asyncio
import audioop
import json
import os
import struct
from contextvars import ContextVar
from urllib.parse import urlsplit

from websockets.asyncio.client import connect

backend_token = ContextVar("backend_token", default=None)

INPUT = 640  # 20 ms, mono signed PCM16, 16 kHz
OUTPUT = 960  # 20 ms at 24 kHz


def decode_mulaw(data: bytes) -> bytes:
    """8 → 16 kHz sample-and-hold. Preserve duration across packet boundaries."""
    raw = audioop.ulaw2lin(data, 2)
    out = bytearray(2 * len(raw))
    out[0::4] = out[2::4] = raw[0::2]
    out[1::4] = out[3::4] = raw[1::2]
    return bytes(out)


def encode_mulaw(pcm: bytes) -> bytes:
    """24 → 8 kHz box-filter decimation. Pad just the final incomplete sample."""
    data = pcm + bytes(-len(pcm) % 6)
    out = bytearray(len(data) // 3)
    for i, (a, b, c) in enumerate(struct.iter_unpack("<hhh", data)):
        struct.pack_into("<h", out, 2 * i, (a + b + c) // 3)
    return audioop.lin2ulaw(bytes(out), 2)


async def race(*jobs):
    """Terminate both directions and surface errors if either direction exits."""
    tasks = [asyncio.create_task(job) for job in jobs]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def bridge(url, source, play, clear, *, events=None, controls=None):
    """Forward a 16 kHz PCM async iterator and play a 24 kHz PCM reply."""
    uri = urlsplit(url)
    if (
        uri.scheme != "ws"
        or uri.hostname != "127.0.0.1"
        or uri.username
        or uri.password
    ):
        raise ValueError("Use a local ws://127.0.0.1 backend")
    if events is not None:
        if uri.path not in ("", "/", "/events") or uri.query or uri.fragment:
            raise ValueError("WebRTC events need a direct Bloodstream backend")
        url = uri._replace(path="/events").geturl()
    token = backend_token.get() or os.environ.get("BLOODSTREAM_TOKEN")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with connect(
        url,
        additional_headers=headers,
        proxy=None,
        compression=None,
        max_size=131072 if events is not None else 4096,
        max_queue=8,
        open_timeout=5,
        close_timeout=2,
    ) as ws:

        async def upload():
            pending = bytearray()
            async for block in source:
                if len(block) > 32000 or len(block) % 2:
                    raise ValueError("Expected at most one second of aligned PCM16")
                pending.extend(block)
                while len(pending) >= INPUT:
                    await ws.send(bytes(pending[:INPUT]))
                    del pending[:INPUT]

        async def send_controls():
            while True:
                command = await controls.get()
                if command != "interrupt":
                    raise ValueError("Unknown media control")
                await ws.send(command)

        def emit(kind, **fields):
            if events is not None:
                events({"type": kind, **fields})

        async def download():
            speaking = False
            async for message in ws:
                if isinstance(message, bytes):
                    if not message or len(message) > OUTPUT or len(message) % 2:
                        raise ValueError(
                            "Unexpected PCM response, check --vad streaming mode"
                        )
                    if not speaking:
                        emit("bot-started-speaking")
                        speaking = True
                    await play(message)
                    continue
                if message in ("interrupted", "turn_done") or message.startswith(
                    "error:"
                ):
                    if message != "turn_done":
                        await clear()
                    if speaking:
                        emit("bot-stopped-speaking")
                        speaking = False
                    if message.startswith("error:"):
                        if events is None:
                            raise RuntimeError(
                                "Bloodstream rejected a turn, check the backend logs"
                            )
                        # Keep backend errors private and the next turn usable.
                        emit(
                            "error",
                            message="Voice turn failed. Check the server configuration.",
                        )
                    else:
                        emit(message)
                    continue
                if events is None:
                    raise ValueError("Unexpected backend message")
                event = json.loads(message)
                if event["type"] == "metrics":
                    emit("metrics", **event["data"])
                else:
                    events(event)

        jobs = [upload(), download()]
        if controls is not None:
            jobs.append(send_controls())
        await race(*jobs)
