"""CPU used by a single server holding established, silent WebSockets."""

import argparse
import asyncio
import hashlib
import json
import os
import time
from contextlib import AsyncExitStack
from pathlib import Path

import psutil
from websockets.asyncio.client import connect


async def measure(binary, count, seconds):
    server = await asyncio.create_subprocess_exec(
        str(binary),
        "stream-mock",
        "--serve",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        env={
            "PATH": os.environ["PATH"],
            "BLOODSTREAM_PORT": "0",
            "BLOODSTREAM_MAX_SESSIONS": str(count),
        },
    )
    try:
        line = await asyncio.wait_for(server.stdout.readline(), timeout=5)
        url = line.decode().split()[-1]
        assert url.startswith("ws://127.0.0.1:")
        process = psutil.Process(server.pid)
        async with AsyncExitStack() as stack:
            sockets = []
            for start in range(0, count, 32):
                sockets.extend(
                    await asyncio.gather(
                        *(
                            stack.enter_async_context(
                                connect(url, proxy=None, ping_interval=None)
                            )
                            for _ in range(min(32, count - start))
                        )
                    )
                )
            await asyncio.sleep(0.25)
            initial = sum(process.cpu_times()[:2])
            start = time.monotonic()
            await asyncio.sleep(seconds)
            elapsed = time.monotonic() - start
            used = sum(process.cpu_times()[:2]) - initial
            rss = process.memory_info().rss
            # Verify every peer still responds, outside the timed interval.
            async with asyncio.timeout(10):
                pongs = await asyncio.gather(*(ws.ping() for ws in sockets))
                await asyncio.gather(*pongs)
            await asyncio.gather(*(ws.close() for ws in sockets))
            return {
                "sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
                "sessions": count,
                "seconds": round(elapsed, 4),
                "server_cpu_seconds": round(used, 6),
                "one_core_percent": round(100 * used / elapsed, 4),
                "rss_bytes": rss,
                "verified_peers": len(pongs),
            }
    finally:
        if server.returncode is None:
            server.terminate()
        await server.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--binary",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "bloodstream",
    )
    parser.add_argument("--sessions", type=int, nargs="+", default=[1, 100, 1000])
    parser.add_argument("--seconds", type=float, default=5)
    args = parser.parse_args()
    if not (0 < args.seconds < 150 and all(1 <= n <= 1024 for n in args.sessions)):
        parser.error("Use 1–1024 sessions and a duration between 0 and 150 seconds")
    for sessions in args.sessions:
        row = asyncio.run(measure(args.binary.resolve(), sessions, args.seconds))
        print(json.dumps(row), flush=True)
