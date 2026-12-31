"""Single-peer browser demo. Host ICE candidates only, no STUN/TURN credentials."""

import asyncio
import fractions
import time
from pathlib import Path

from aiohttp import web
from aiortc import (
    MediaStreamError,
    MediaStreamTrack,
    RTCConfiguration,
    RTCPeerConnection,
    RTCSessionDescription,
)
from av import AudioFrame, AudioResampler

from .client import OUTPUT, bridge, race


async def microphone(track):
    converter = AudioResampler(format="s16", layout="mono", rate=16000)
    while True:
        try:
            frame = await track.recv()
        except MediaStreamError:
            return
        for chunk in converter.resample(frame):
            yield bytes(chunk.planes[0])[: chunk.samples * 2]


class Speaker(MediaStreamTrack):
    kind = "audio"

    def __init__(self):
        super().__init__()
        self.samples = asyncio.Queue(maxsize=25)
        self.pts = 0
        self.deadline = None

    async def clear(self):
        while not self.samples.empty():
            self.samples.get_nowait()

    async def recv(self):
        if self.deadline is None:
            self.deadline = time.monotonic()
        await asyncio.sleep(max(0, self.deadline - time.monotonic()))
        self.deadline = max(time.monotonic() - 0.02, self.deadline) + 0.02
        data = b"" if self.samples.empty() else self.samples.get_nowait()
        frame = AudioFrame(format="s16", layout="mono", samples=OUTPUT // 2)
        frame.planes[0].update(data.ljust(OUTPUT, b"\0"))
        frame.sample_rate = 24000
        frame.pts = self.pts
        frame.time_base = fractions.Fraction(1, 24000)
        self.pts += frame.samples
        return frame


async def negotiate(sdp, backend):
    peer = RTCPeerConnection(RTCConfiguration(iceServers=[]))
    stopped = asyncio.Event()

    @peer.on("connectionstatechange")
    def changed():
        if peer.connectionState in ("failed", "closed", "disconnected"):
            stopped.set()

    try:
        await peer.setRemoteDescription(RTCSessionDescription(sdp=sdp, type="offer"))
        receivers = peer.getReceivers()
        if (
            len(receivers) != 1
            or not receivers[0].track
            or receivers[0].track.kind != "audio"
        ):
            raise ValueError("Offer exactly one microphone")
        speaker = Speaker()
        peer.addTrack(speaker)
        await peer.setLocalDescription(await peer.createAnswer())
    except BaseException:
        await peer.close()
        raise

    async def run_call():
        try:
            await race(
                bridge(
                    backend,
                    microphone(receivers[0].track),
                    speaker.samples.put,
                    speaker.clear,
                ),
                stopped.wait(),
            )
        finally:
            await peer.close()

    return peer.localDescription.sdp, asyncio.create_task(run_call())


async def run(args):
    url = f"http://127.0.0.1:{args.port}"
    pending = asyncio.get_running_loop().create_future()
    gate = asyncio.Lock()

    async def offer(request):
        # Keep signaling private to the served page and reject cross-origin offers.
        if request.host != url[7:] or request.headers.get("Origin") != url:
            raise web.HTTPForbidden()
        if gate.locked() or pending.done():
            raise web.HTTPConflict()
        async with gate:
            candidate, task = await negotiate(await request.text(), args.backend)
            pending.set_result(task)
        return web.Response(text=candidate, content_type="application/sdp")

    async def page(request):
        if request.host != url[7:]:
            raise web.HTTPForbidden()
        return web.FileResponse(Path(__file__).with_name("webrtc.html"))

    app = web.Application(client_max_size=65536)
    app.router.add_get("/", page)
    app.router.add_post("/offer", offer)
    runner = web.AppRunner(app)
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", args.port).start()
        print(f"Open {url}/ and choose Start", flush=True)
        task = await pending
        await task
    finally:
        await runner.cleanup()
