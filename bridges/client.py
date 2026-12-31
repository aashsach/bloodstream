"""One full-duplex connection per call to a Bloodstream stream-* --vad server."""

import asyncio
import audioop
import os
import struct
from urllib.parse import urlsplit

from websockets.asyncio.client import connect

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


async def bridge(url, source, play, clear):
    """Forward a 16 kHz PCM async iterator and play a 24 kHz PCM reply."""
    uri = urlsplit(url)
    if (
        uri.scheme != "ws"
        or uri.hostname != "127.0.0.1"
        or uri.username
        or uri.password
    ):
        raise ValueError("Use a local ws://127.0.0.1 backend")
    token = os.environ.get("BLOODSTREAM_TOKEN")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with connect(
        url,
        additional_headers=headers,
        proxy=None,
        compression=None,
        max_size=4096,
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

        async def download():
            async for message in ws:
                if isinstance(message, bytes):
                    if not message or len(message) > OUTPUT or len(message) % 2:
                        raise ValueError(
                            "Unexpected PCM response, check --vad streaming mode"
                        )
                    await play(message)
                elif message == "interrupted":
                    await clear()
                elif message != "turn_done":
                    raise RuntimeError(
                        "Bloodstream rejected a turn, check the backend logs"
                    )

        await race(upload(), download())
