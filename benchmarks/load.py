"""uv run --with websockets==15.0.1 --with psutil python benchmarks/load.py"""

import argparse
import asyncio
import json
import math
import os
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

import psutil
from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException


async def dial(url, index, admission, retries, errors):
    """Retry only initial transport resets. Never replay a turn or an HTTP rejection."""
    for attempt in range(retries + 1):
        try:
            async with admission:
                return await connect(url, proxy=None, open_timeout=20, close_timeout=3)
        except (OSError, WebSocketException) as exc:
            errors[type(exc).__name__] += 1
            if attempt == retries or not isinstance(
                exc, (ConnectionResetError, ConnectionAbortedError)
            ):
                return None
            # Deterministic jitter spreads the retry burst over a widening window.
            await asyncio.sleep((0.025 + (index * 37 % 101) / 4000) * 2**attempt)


def percentiles(data):
    data.sort()
    return {
        f"p{q}": round(data[math.ceil(q * len(data) / 100) - 1], 2)
        for q in (50, 95, 99)
    }


async def measure(binary, count, rounds, seconds, *, burst=False, retries=0):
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
            width = count if burst else min(count, 32)
            admission = asyncio.Semaphore(width)
            first, complete, rss, fds = [], [], [], []
            errors = Counter()
            start = time.monotonic()
            peers = await asyncio.gather(
                *(
                    dial(url, index, admission, retries, errors)
                    for index in range(count)
                )
            )
            failed = peers.count(None)
            report = {
                "sessions": count,
                "concurrent_opens": width,
                "max_retries": retries,
                "attempts": count - failed + sum(errors.values()),
                "connection_errors": dict(errors),
                "failed_sessions": failed,
                "admission_ms": round((time.monotonic() - start) * 1000, 2),
                "turns": 0,
            }
            # A partial group must not produce deceptively healthy turn timings.
            if failed:
                await asyncio.gather(*(ws.close() for ws in peers if ws is not None))
                return report

            async def session(index, ws):
                async with ws:
                    i = 0
                    while i < rounds or time.monotonic() - start < seconds:
                        t = time.perf_counter()
                        await ws.send(b"\x00\x10" * 320)
                        await ws.send("turn_end")
                        size = 0
                        async with asyncio.timeout(15):
                            while (frame := await ws.recv()) != "turn_done":
                                if not isinstance(frame, bytes):
                                    raise TypeError(
                                        f"Unexpected server message: {frame}"
                                    )
                                if not size:
                                    first.append((time.perf_counter() - t) * 1000)
                                size += len(frame)
                        if size != 11520:
                            raise RuntimeError(
                                f"Expected 11520 PCM bytes, received {size}"
                            )
                        complete.append((time.perf_counter() - t) * 1000)
                        if index == 0:
                            rss.append(proc.memory_info().rss)
                            fds.append(proc.num_fds())
                        i += 1

            async with asyncio.TaskGroup() as group:
                for index, ws in enumerate(peers):
                    group.create_task(session(index, ws))

            return {
                **report,
                "turns": len(complete),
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
    parser.add_argument(
        "--burst", action="store_true", help="Launch all handshakes together"
    )
    parser.add_argument(
        "--retries",
        type=int,
        default=0,
        choices=range(5),
        help="Retry initial TCP resets only",
    )
    parser.add_argument("--trials", type=int, default=1)
    args = parser.parse_args()
    if (
        not all(1 <= n <= 1024 for n in args.sessions)
        or min(args.trials, args.rounds) < 1
        or args.seconds < 0
    ):
        parser.error(
            "Use 1–1024 sessions, positive trials and rounds, and nonnegative seconds"
        )
    incomplete = False
    for n in args.sessions:
        for trial in range(1, args.trials + 1):
            result = asyncio.run(
                measure(
                    args.binary,
                    n,
                    args.rounds,
                    args.seconds,
                    burst=args.burst,
                    retries=args.retries,
                )
            )
            print(json.dumps({"trial": trial, **result}), flush=True)
            incomplete |= bool(result["failed_sessions"])
    sys.exit(int(incomplete))
