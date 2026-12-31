"""Run differential checks and time warmed local WebSocket turns across processes."""

import argparse
import asyncio
import json
import math
import os
import platform
import statistics
import struct
import sys
import time
from contextlib import AsyncExitStack, asynccontextmanager
from importlib.metadata import version
from pathlib import Path

import psutil
from websockets.asyncio.client import connect

HERE = Path(__file__).resolve().parent
# Two distinguishable 40 ms blocks. Feed each mock in 20 ms packets.
PCM = struct.pack("<1280h", *(i * 37 % 30001 - 15000 for i in range(1280)))
PACKETS = tuple(PCM[i : i + 640] for i in range(0, len(PCM), 640))
EXPECTED = (bytes(1920), bytes(1920), "turn_done")


@asynccontextmanager
async def server(engine, binary, mode):
    command = (
        [str(binary), mode]
        if engine in ("bloodstream", "flowcat")
        else [sys.executable, "-B", str(HERE / "pipecat_reference.py"), mode]
    )
    # Only local mocks. Neither server needs the caller's provider credentials.
    env = {k: os.environ[k] for k in ("PATH", "HOME", "TMPDIR", "LANG") if k in os.environ}
    proc = await asyncio.create_subprocess_exec(
        *command,
        env={**env, "BLOODSTREAM_PORT": "0"},
        stdout=asyncio.subprocess.PIPE,
    )
    try:
        line = (await asyncio.wait_for(proc.stdout.readline(), 30)).decode().strip()
        if not line.startswith("Listening on ws://127.0.0.1:"):
            raise RuntimeError(f"{engine} startup failed: {line!r}")
        url = line.split()[-1]
        async with connect(
            url, compression=None, ping_interval=None, proxy=None, close_timeout=3
        ) as ws:
            yield ws, psutil.Process(proc.pid)
        code = await asyncio.wait_for(proc.wait(), 10)
        if code:
            raise RuntimeError(f"{engine} exited with {code}")
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


async def receive(ws):
    return await asyncio.wait_for(ws.recv(), timeout=5)


async def turn(ws):
    for packet in PACKETS:
        await ws.send(packet)
    start = time.perf_counter_ns()
    await ws.send("turn_end")
    first = await receive(ws)
    delay = (time.perf_counter_ns() - start) / 1e6
    frames = first, await receive(ws), await receive(ws)
    if frames != EXPECTED:
        raise AssertionError(f"unexpected mock wire sequence {describe(frames)}")
    return frames, delay


def describe(frames):
    return [f"PCM[{len(f)}]" if isinstance(f, bytes) else f for f in frames]


async def differential(engine, binary):
    async with server(engine, binary, "echo") as (ws, _):
        await ws.send(PCM)
        echo = await receive(ws), await receive(ws)
        if echo != (PCM[:1280], PCM[1280:]):
            raise AssertionError(f"{engine}: echo content or order changed")
    async with server(engine, binary, "mock") as (ws, _):
        await ws.send(PCM)
        await ws.send("interrupt")
        await ws.send("turn_end")
        empty = await receive(ws)
        if empty != "error: empty turn":
            raise AssertionError(f"{engine}: interruption didn't clear input")
        one, _ = await turn(ws)
        two, _ = await turn(ws)
    return {"echo": echo, "interrupt": (empty,), "two_turns": one + two}


def cpu(proc):
    usage = proc.cpu_times()
    return usage.user + usage.system


async def trial(engine, binary, count, turns):
    async with AsyncExitStack() as stack:
        sessions = []
        for _ in range(count):
            sessions.append(await stack.enter_async_context(server(engine, binary, "mock")))
        sockets, servers = zip(*sessions)
        await asyncio.gather(*(turn(ws) for ws in sockets))
        # Pipecat and Bloodstream pace their final 40 ms buffer differently.
        # Let both queues drain, then use the same client cadence for each group.
        await asyncio.sleep(0.12)
        initial = [cpu(p) for p in servers]
        first_audio_ms = []
        for _ in range(turns):
            start = time.perf_counter()
            results = await asyncio.gather(*(turn(ws) for ws in sockets))
            first_audio_ms.extend(delay for _, delay in results)
            await asyncio.sleep(max(0, 0.12 - (time.perf_counter() - start)))
        elapsed = sum(cpu(p) - start for p, start in zip(servers, initial))
        rss = sum(p.memory_info().rss for p in servers)
        return {
            "engine": engine,
            "sessions": count,
            "ttfa_ms": first_audio_ms,
            "server_cpu_ms_per_turn": 1000 * elapsed / (turns * count),
            "server_rss_mib": rss / (1024 * 1024),
        }


def summarize(samples):
    groups = {}
    for row in samples:
        groups.setdefault((row["sessions"], row["engine"]), []).append(row)
    for (count, engine), group in sorted(groups.items()):
        delays = sorted(x for row in group for x in row["ttfa_ms"])
        yield {
            "engine": engine,
            "sessions": count,
            "turns": len(delays),
            "ttfa_median_ms": round(statistics.median(delays), 3),
            "ttfa_p95_ms": round(delays[math.ceil(0.95 * len(delays)) - 1], 3),
            "server_cpu_ms_per_turn": round(
                statistics.median(r["server_cpu_ms_per_turn"] for r in group), 3
            ),
            "server_rss_mib": round(statistics.median(r["server_rss_mib"] for r in group), 2),
        }


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=HERE.parent / "bloodstream")
    parser.add_argument("--flowcat", type=Path, help="Also test this Rust flowcat-reference executable")
    parser.add_argument("--turns", type=int, default=10)
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--sessions", type=int, nargs="+", default=[1, 4])
    parser.add_argument("--check-only", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if min(args.trials, args.turns, *args.sessions) < 1:
        parser.error("all counts must be positive")
    binary = args.binary.resolve(strict=True)
    actual = await differential("bloodstream", binary)
    binaries = {"bloodstream": binary, "pipecat": None}
    if args.flowcat:
        binaries["flowcat"] = args.flowcat.resolve(strict=True)
    engines = tuple(binaries)
    for engine in engines[1:]:
        reference = await differential(engine, binaries[engine])
        if actual != reference:
            raise AssertionError(f"Bloodstream and {engine} traces differ")
    report = {
        "platform": platform.platform(),
        "python": platform.python_version(),
        "versions": {name: version(name) for name in ("pipecat-ai", "websockets", "psutil")},
        "traces": {k: describe(v) for k, v in actual.items()},
        "samples": [],
    }
    print("Differential passed for", ", ".join(engines), report["traces"], flush=True)
    if not args.check_only:
        for count in args.sessions:
            for i in range(args.trials):
                # Rotate first position to distribute startup and background load.
                offset = i % len(engines)
                for engine in engines[offset:] + engines[:offset]:
                    sample = await trial(engine, binaries[engine], count, args.turns)
                    report["samples"].append(sample)
                    print(f"{engine} {count} session(s), trial {i + 1} passed", flush=True)
        report["summary"] = list(summarize(report["samples"]))
        print(json.dumps(report["summary"], indent=2))
    if args.output:
        args.output.write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    asyncio.run(main())
