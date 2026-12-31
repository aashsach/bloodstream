"""uv run --with websockets==15.0.1 --with psutil python benchmarks/load.py"""

import argparse
import asyncio
import json
import math
import os
import subprocess
import time
from pathlib import Path

import psutil
from websockets.asyncio.client import connect


async def measure(binary, count, rounds, seconds):
    env = dict(
        os.environ,
        BLOODSTREAM_PORT="0",
        BLOODSTREAM_TOKEN="",
        BLOODSTREAM_MAX_SESSIONS=str(count),
    )
    with subprocess.Popen(  # noqa: ASYNC220
        [binary, "stream-mock", "--serve"],
        env=env,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    ) as server:
        try:
            url = server.stdout.readline().split()[-1]
            proc = psutil.Process(server.pid)
            admission = asyncio.Semaphore(32)
            barrier = asyncio.Barrier(count)
            first, complete, rss, fds = [], [], [], []
            start = time.monotonic()

            async def session(index):
                async with admission:
                    ws = await connect(
                        url, proxy=None, open_timeout=20, close_timeout=3
                    )
                async with ws:
                    await asyncio.wait_for(barrier.wait(), 25)
                    i = 0
                    while i < rounds or time.monotonic() - start < seconds:
                        t = time.perf_counter()
                        await ws.send(b"\x00\x10" * 320)
                        await ws.send("turn_end")
                        size = 0
                        async with asyncio.timeout(15):
                            while (frame := await ws.recv()) != "turn_done":
                                assert isinstance(frame, bytes), frame
                                if not size:
                                    first.append((time.perf_counter() - t) * 1000)
                                size += len(frame)
                        assert size == 11520, size
                        complete.append((time.perf_counter() - t) * 1000)
                        if index == 0:
                            rss.append(proc.memory_info().rss)
                            fds.append(proc.num_fds())
                        i += 1

            async with asyncio.TaskGroup() as group:
                for index in range(count):
                    group.create_task(session(index))

            def percentiles(data):
                data.sort()
                return {
                    f"p{q}": round(data[math.ceil(q * len(data) / 100) - 1], 2)
                    for q in (50, 95, 99)
                }

            return {
                "sessions": count,
                "turns": len(first),
                "seconds": round(time.monotonic() - start, 2),
                "first_audio_ms": percentiles(first),
                "turn_ms": percentiles(complete),
                "rss_bytes_first_peak_last": [rss[0], max(rss), rss[-1]],
                "fds_first_peak_last": [fds[0], max(fds), fds[-1]],
                "server_cpu_seconds": round(sum(proc.cpu_times()[:2]), 3),
            }
        finally:
            server.terminate()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--binary", default=Path(__file__).resolve().parents[1] / "bloodstream"
    )
    parser.add_argument("--sessions", nargs="+", type=int, default=[10, 50, 100, 500])
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--seconds", type=float, default=0)
    args = parser.parse_args()
    for n in args.sessions:
        print(
            json.dumps(asyncio.run(measure(args.binary, n, args.rounds, args.seconds))),
            flush=True,
        )
