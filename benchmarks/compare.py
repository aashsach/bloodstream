"""Run differential checks and time warmed local WebSocket turns across processes."""

import argparse
import asyncio
import hashlib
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


def streaming_reply():
    """Reference samples for mock.beep, independently checked on every turn."""
    levels = [12 - abs((i + 12) % 48 - 24) for i in range(480)]
    packet = struct.pack("<480h", *(level * 128 for level in levels))
    return (packet,) * 12 + ("turn_done",)


STREAM_EXPECTED = streaming_reply()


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


async def turn(ws, expected=EXPECTED):
    for packet in PACKETS:
        await ws.send(packet)
    start = time.perf_counter_ns()
    await ws.send("turn_end")
    first = await receive(ws)
    delay = (time.perf_counter_ns() - start) / 1e6
    frames = (first, *[await receive(ws) for _ in expected[1:]])
    complete = (time.perf_counter_ns() - start) / 1e6
    if frames != expected:
        raise AssertionError(f"unexpected mock wire sequence {describe(frames)}")
    return delay, complete


def describe(frames):
    return [f"PCM[{len(f)}]" if isinstance(f, bytes) else f for f in frames]


EMPTY = ("error: empty turn",)
# Name, messages to send without waiting, exact wire replies. These traces
# exercise framing and turn state independently of timed request/response.
MOCK_CASES = (
    ("empty", ("turn_end",), EMPTY),
    ("interrupt", (PCM, "interrupt", "turn_end"), EMPTY),
    ("double_interrupt", (*PACKETS, "interrupt", "interrupt", "turn_end"), EMPTY),
    ("recover", (PCM, "interrupt", b"\x01\x00", "turn_end"), EXPECTED),
    ("empty_after_reply", ("turn_end",), EMPTY),
    ("long_turn", (*PACKETS * 25, "turn_end"), EXPECTED),
    ("queued_turns", (PCM, "turn_end", PACKETS[0], "turn_end"), EXPECTED * 2),
)


async def exchange(ws, name, messages, expected):
    for message in messages:
        await ws.send(message)
    replies = []
    for index, value in enumerate(expected):
        frame = await receive(ws)
        if frame != value:
            raise AssertionError(
                f"{name} frame {index} mismatch: got {describe([frame])}, expected {describe([value])}"
            )
        replies.append(frame)
    return tuple(replies)


async def split_echo(ws, engine):
    # Pipecat coalesces packets in the output transport. Keep the observed
    # message sizes as evidence and compare actual ordered samples.
    for packet in PACKETS:
        await ws.send(packet)
    joined = bytearray()
    lengths = []
    while len(joined) < len(PCM):
        frame = await receive(ws)
        if not isinstance(frame, bytes) or not frame or len(frame) % 2:
            raise AssertionError(f"{engine}: invalid split echo frame")
        lengths.append(len(frame))
        joined.extend(frame)
    if joined != PCM:
        raise AssertionError(f"{engine}: split echo changed samples")
    return lengths


async def differential(engine, binary, streaming=False):
    traces = {}
    if streaming:
        # The streamed server intentionally has different early-turn and
        # interruption semantics. Only compare shared explicit-turn behavior.
        async with server(engine, binary, "stream-mock") as (ws, _):
            for name, clips in (
                ("single_input", [PCM]),
                ("packetized", PACKETS),
                ("long_turn", PACKETS * 25),
            ):
                traces[name] = await exchange(ws, name, (*clips, "turn_end"), STREAM_EXPECTED)
        return traces, []
    async with server(engine, binary, "echo") as (ws, _):
        chunks = PCM[:1280], PCM[1280:]
        traces["echo"] = await exchange(ws, "echo", [PCM], chunks)
        traces["echo_burst"] = await exchange(ws, "echo_burst", chunks[::-1], chunks[::-1])
        lengths = await split_echo(ws, engine)
    async with server(engine, binary, "mock") as (ws, _):
        for name, messages, expected in MOCK_CASES:
            traces[name] = await exchange(ws, f"{engine}/{name}", messages, expected)
        one = await exchange(ws, "turn_one", (*PACKETS, "turn_end"), EXPECTED)
        two = await exchange(ws, "turn_two", (*PACKETS, "turn_end"), EXPECTED)
        traces["two_turns"] = one + two
        # A final sentinel catches delayed extra output from the preceding turns.
        await exchange(ws, "final_empty", ("turn_end",), EMPTY)
    return traces, lengths


def cpu(proc):
    usage = proc.cpu_times()
    return usage.user + usage.system


async def trial(engine, binary, count, turns, streaming=False):
    mode = "stream-mock" if streaming else "mock"
    expected = STREAM_EXPECTED if streaming else EXPECTED
    cadence = 0.30 if streaming else 0.12
    async with AsyncExitStack() as stack:
        sessions = []
        for _ in range(count):
            sessions.append(await stack.enter_async_context(server(engine, binary, mode)))
        sockets, servers = zip(*sessions)
        await asyncio.gather(*(turn(ws, expected) for ws in sockets))
        # Let warm-up audio drain, then use the same cadence for all engines.
        await asyncio.sleep(cadence)
        initial = [cpu(p) for p in servers]
        first_audio_ms = []
        turn_done_ms = []
        for _ in range(turns):
            start = time.perf_counter()
            results = await asyncio.gather(*(turn(ws, expected) for ws in sockets))
            first_audio_ms.extend(first for first, _ in results)
            turn_done_ms.extend(done for _, done in results)
            await asyncio.sleep(max(0, cadence - (time.perf_counter() - start)))
        elapsed = sum(cpu(p) - start for p, start in zip(servers, initial))
        rss = sum(p.memory_info().rss for p in servers)
        return {
            "engine": engine,
            "sessions": count,
            "ttfa_ms": first_audio_ms,
            "turn_done_ms": turn_done_ms,
            "server_cpu_ms_per_turn": 1000 * elapsed / (turns * count),
            "server_rss_mib": rss / (1024 * 1024),
        }


def summarize(samples):
    groups = {}
    for row in samples:
        groups.setdefault((row["sessions"], row["engine"]), []).append(row)
    for (count, engine), group in sorted(groups.items()):
        delays = sorted(x for row in group for x in row["ttfa_ms"])
        done = sorted(x for row in group for x in row["turn_done_ms"])
        yield {
            "engine": engine,
            "done_median_ms": round(statistics.median(done), 3),
            "done_p95_ms": round(done[math.ceil(0.95 * len(done)) - 1], 3),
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
    parser.add_argument(
        "--streaming-runtime",
        action="store_true",
        help="Match the native stream-mock 240 ms tone and 20 ms pacing",
    )
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if min(args.trials, args.turns, *args.sessions) < 1:
        parser.error("all counts must be positive")
    binary = args.binary.resolve(strict=True)
    split = {}
    streaming = args.streaming_runtime
    actual, split["bloodstream"] = await differential("bloodstream", binary, streaming)
    binaries = {"bloodstream": binary, "pipecat": None}
    if args.flowcat:
        binaries["flowcat"] = args.flowcat.resolve(strict=True)
    engines = tuple(binaries)
    digests = {
        engine: hashlib.sha256((path or HERE / "pipecat_reference.py").read_bytes()).hexdigest()
        for engine, path in binaries.items()
    }
    for engine in engines[1:]:
        reference, split[engine] = await differential(engine, binaries[engine], streaming)
        if actual != reference:
            raise AssertionError(f"Bloodstream and {engine} traces differ")
    expected = STREAM_EXPECTED if streaming else EXPECTED
    report = {
        "platform": platform.platform(),
        "mode": "stream-mock" if streaming else "mock",
        "cadence_ms": 300 if streaming else 120,
        "pcm_sha256": hashlib.sha256(b"".join(expected[:-1])).hexdigest(),
        "executable_or_script_sha256": digests,
        "python": platform.python_version(),
        "versions": {name: version(name) for name in ("pipecat-ai", "websockets", "psutil")},
        "traces": {k: describe(v) for k, v in actual.items()},
        "samples": [],
    }
    print("Differential passed for", ", ".join(engines), report["traces"], flush=True)
    if not streaming:
        report["split_echo_packet_bytes"] = split
        print("Split echo packet bytes (identical samples)", split, flush=True)
    if not args.check_only:
        for count in args.sessions:
            for i in range(args.trials):
                # Rotate first position to distribute startup and background load.
                offset = i % len(engines)
                for engine in engines[offset:] + engines[:offset]:
                    sample = await trial(engine, binaries[engine], count, args.turns, streaming)
                    report["samples"].append(sample)
                    print(f"{engine} {count} session(s), trial {i + 1} passed", flush=True)
        report["summary"] = list(summarize(report["samples"]))
        print(json.dumps(report["summary"], indent=2))
    if args.output:
        args.output.write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    asyncio.run(main())
