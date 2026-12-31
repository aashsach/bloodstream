"""Launch a private streaming backend with a loopback WebRTC playground."""

import asyncio
import os
import secrets
import signal
import webbrowser
from contextlib import asynccontextmanager
from pathlib import Path

from . import webrtc
from .client import backend_token, race
from .realtime import Realtime

ROOT = Path(__file__).resolve().parents[1]


@asynccontextmanager
async def backend(live=False):
    """Pass credentials only to the native process, never to the browser."""
    binary = ROOT / "bloodstream"
    if not binary.is_file():
        build = await asyncio.create_subprocess_exec(
            "blood", "build", "--release", cwd=ROOT
        )
        if await build.wait():
            raise RuntimeError("Could not build the Bloodstream executable")
    token = secrets.token_urlsafe(32)
    env = dict(os.environ, BLOODSTREAM_PORT="0", BLOODSTREAM_TOKEN=token)
    child = await asyncio.create_subprocess_exec(
        binary,
        "stream-openai" if live else "stream-mock",
        "--serve",
        "--vad",
        stdout=asyncio.subprocess.PIPE,
        env=env,
    )
    try:
        async with asyncio.timeout(10):
            line = (await child.stdout.readline()).decode().strip()
        if not line.startswith("Listening on ws://127.0.0.1:"):
            raise RuntimeError(
                "Native backend failed to start. Check its configuration."
            )
        marker = backend_token.set(token)
        try:
            yield line.split()[-1], child
        finally:
            backend_token.reset(marker)
    finally:
        if child.returncode is None:
            child.terminate()
            try:
                await asyncio.wait_for(child.wait(), 3)
            except TimeoutError:
                child.kill()
                await child.wait()


async def run(args):
    mode = "live" if args.live else "mock"
    if args.realtime:
        mode = "realtime"
        try:
            args.direct = Realtime(os.environ.pop("OPENAI_API_KEY", ""))
        except ValueError as exc:
            raise SystemExit(str(exc)) from None
    args.voice_mode = mode
    url = f"http://127.0.0.1:{args.port}/"

    def ready():
        print(f"Playground ({mode}) {url}", flush=True)
        if args.realtime:
            print(f"Local access code (30 minutes) {args.direct.code}", flush=True)
        if not args.no_open:
            webbrowser.open(url)

    loop = asyncio.get_running_loop()
    stop = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    try:
        args.ready = ready
        if args.realtime:
            await race(webrtc.run(args), stop.wait())
            return
        async with backend(args.live) as (args.backend, child):

            async def monitor():
                status = await child.wait()
                raise RuntimeError(f"Backend exited with status {status}")

            await race(webrtc.run(args), monitor(), stop.wait())
    finally:
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.remove_signal_handler(sig)
