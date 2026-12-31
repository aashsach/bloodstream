"""Exercise the streaming dispatcher with silent peers and no periodic pings."""

import asyncio
import os
from pathlib import Path
from urllib.parse import urlsplit

from websockets.asyncio.client import connect
from websockets.frames import OP_BINARY, OP_TEXT, Frame

BINARY = Path(__file__).resolve().parents[1] / "bloodstream"
PCM = b"\x10\x00" * 320


def client(url):
    return connect(
        url, proxy=None, ping_interval=None, compression=None, close_timeout=1
    )


async def reply(ws):
    for _ in range(12):
        chunk = await ws.recv()
        assert isinstance(chunk, bytes) and len(chunk) == 960, chunk
    assert await ws.recv() == "turn_done"


async def exercise(url):
    # Keep a handshake pending even as established sockets come and go. The
    # server must expire it after five seconds without any further network I/O.
    reader, writer = await asyncio.open_connection("127.0.0.1", urlsplit(url).port)
    opened = asyncio.get_running_loop().time()
    try:
        writer.write(b"GET /")
        await writer.drain()
        async with client(url) as partial, client(url + "/booking") as booking:
            # Stop in the middle of a masked frame. Neither this peer nor a
            # pending handshake should delay cancellation on another socket.
            frame = Frame(OP_BINARY, PCM).serialize(mask=True)
            partial.transport.write(frame[:13])
            async with client(url) as active:
                await active.send(PCM)
                await active.send("turn_end")
                assert len(await active.recv()) == 960
                await active.send("cancel")
                await active.wait_closed()
                assert active.close_code == 1000

            # A single write spans several dispatcher budgets. Once the kernel
            # buffer drains, only the ready queue can advance through the rest.
            # Only the worker's result signal should wake the dispatcher.
            burst = b"".join(
                Frame(OP_BINARY, PCM).serialize(mask=True) for _ in range(40)
            )
            end = Frame(OP_TEXT, b"turn_end").serialize(mask=True)
            booking.transport.write(burst + end)
            async with asyncio.timeout(3):
                await reply(booking)

            # Finishing the outstanding partial frame wakes just that session.
            # Independent playback deadlines must drain both replies.
            partial.transport.write(frame[13:] + end)
            booking.transport.write(Frame(OP_BINARY, PCM).serialize(mask=True) + end)
            async with asyncio.TaskGroup() as group:
                group.create_task(reply(partial))
                group.create_task(reply(booking))
            await booking.wait_closed()
            assert booking.close_code == 1000

        assert await reader.read(1) == b""
        assert asyncio.get_running_loop().time() - opened >= 4.9
    finally:
        writer.close()
        await writer.wait_closed()


async def main():
    server = await asyncio.create_subprocess_exec(
        str(BINARY),
        "stream-mock",
        "--serve",
        env={"PATH": os.environ["PATH"], "BLOODSTREAM_PORT": "0"},
        stdout=asyncio.subprocess.PIPE,
    )
    try:
        async with asyncio.timeout(12):
            url = (await server.stdout.readline()).decode().split()[-1]
            assert url.startswith("ws://127.0.0.1:")
            await exercise(url)
        print(
            "Buffered work, partial frames, cancellation, tool wakeups and timers passed"
        )
    finally:
        if server.returncode is None:
            server.terminate()
        await server.wait()


if __name__ == "__main__":
    asyncio.run(main())
