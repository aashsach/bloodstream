"""Measure the local interruption marker, excluding physical speaker latency."""

import argparse
import asyncio
import hashlib
import json
import os
import time
from pathlib import Path

import psutil
from load import percentiles
from websockets.asyncio.client import connect


async def measure(binary: Path, cycles: int):
    server = await asyncio.create_subprocess_exec(
        str(binary),
        "stream-mock",
        "--serve",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        env={"PATH": os.environ["PATH"], "BLOODSTREAM_PORT": "0"},
    )
    try:
        url = (
            (await asyncio.wait_for(server.stdout.readline(), timeout=5))
            .decode()
            .split()[-1]
        )
        process = psutil.Process(server.pid)
        durations = []
        observed = []
        async with connect(url, proxy=None, open_timeout=5) as ws:
            for _ in range(cycles):
                async with asyncio.timeout(5):
                    await ws.send(b"ab" * 320)
                    await ws.send("turn_end")
                    first = await ws.recv()
                    if not isinstance(first, bytes) or len(first) != 960:
                        raise RuntimeError("Missing initial audio")
                    start = time.perf_counter()
                    await ws.send("interrupt")
                    while (frame := await ws.recv()) != "interrupted":
                        if not isinstance(frame, bytes):
                            raise TypeError(
                                "Expected interruption before turn completion"
                            )
                    durations.append((time.perf_counter() - start) * 1000)
                    # The empty-turn response is a barrier for queued, stale audio.
                    await ws.send("turn_end")
                    if await ws.recv() != "error: empty or duplicate turn":
                        raise RuntimeError("Stale audio or state after interruption")
                    observed.append(process.num_fds())
        return {
            "sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
            "cycles": cycles,
            "interruption_ms": percentiles(durations),
            "max_ms": round(max(durations), 3),
            "fds_first_peak_last": [observed[0], max(observed), observed[-1]],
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
    parser.add_argument("--cycles", type=int, default=200)
    args = parser.parse_args()
    if args.cycles < 1:
        parser.error("cycles must be positive")
    print(json.dumps(asyncio.run(measure(args.binary.resolve(), args.cycles))))
