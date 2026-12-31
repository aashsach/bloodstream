"""Loopback WebRTC audio with SmallWebRTC signaling and a legacy SDP endpoint."""

import asyncio
import fractions
import json
import logging
import secrets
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
from aiortc.exceptions import InvalidStateError, OperationError
from aiortc.sdp import candidate_from_sdp
from av import AudioFrame, AudioResampler

from .client import OUTPUT, bridge, race
from .rtvi import RTVI

CONNECT_TIMEOUT = 30
SIGNAL_TIMEOUT = 10
WASM = Path(__file__).resolve().parents[1] / "wasm" / "bloodstream.wasm"


async def microphone(track, rtvi=None):
    converter = AudioResampler(format="s16", layout="mono", rate=16000)
    while True:
        try:
            frame = await track.recv()
        except MediaStreamError:
            return
        for chunk in converter.resample(frame):
            if rtvi and rtvi.muted:
                yield bytes(chunk.samples * 2)
            else:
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


class Call:
    """One ICE/DTLS peer, speaker FIFO, RTVI channel and backend session."""

    def __init__(self, backend):
        self.id = secrets.token_urlsafe(24)
        self.backend = backend
        self.peer = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        self.speaker = Speaker()
        self.ready = asyncio.Event()
        self.stopped = asyncio.Event()
        self.rtvi = RTVI(disconnect=self.stopped.set)
        self.lock = asyncio.Lock()
        self.task = None
        self.mids = []
        self.candidates = 0
        self.peer.on("datachannel", self.rtvi.attach)

        @self.peer.on("connectionstatechange")
        def changed():
            if self.peer.connectionState == "connected":
                self.ready.set()
            elif self.peer.connectionState in ("failed", "closed", "disconnected"):
                self.stopped.set()

    async def answer(self, sdp):
        async with asyncio.timeout(SIGNAL_TIMEOUT):
            self.candidates = 0
            await self.peer.setRemoteDescription(RTCSessionDescription(sdp, "offer"))
            audio = []
            for transceiver in self.peer.getTransceivers():
                if transceiver.kind == "audio":
                    audio.append(transceiver)
                else:
                    # SmallWebRTC clients can reserve camera and screen-share slots.
                    transceiver.direction = "inactive"
            if len(audio) != 1 or audio[0].receiver.track is None:
                raise ValueError("Offer exactly one microphone")
            if self.task is None:
                self.peer.addTrack(self.speaker)
            await self.peer.setLocalDescription(await self.peer.createAnswer())
            answer = self.peer.localDescription.sdp
            self.mids = [
                line[6:] for line in answer.splitlines() if line.startswith("a=mid:")
            ]
            if self.task is None:
                self.task = asyncio.create_task(self.run(audio[0].receiver.track))
            return {"type": "answer", "sdp": answer, "pc_id": self.id}

    async def relay(self, track):
        # Incomplete handshakes must never consume a backend slot.
        async with asyncio.timeout(CONNECT_TIMEOUT):
            await self.ready.wait()
        await bridge(
            self.backend,
            microphone(track, self.rtvi),
            self.speaker.samples.put,
            self.speaker.clear,
            events=self.rtvi.event if self.peer.sctp else None,
            controls=self.rtvi.controls if self.peer.sctp else None,
        )

    async def run(self, track):
        try:
            await race(self.relay(track), self.stopped.wait())
        finally:
            self.stopped.set()
            self.rtvi.close()
            await self.peer.close()

    async def close(self):
        self.stopped.set()
        if self.task is not None:
            await asyncio.gather(self.task, return_exceptions=True)
        else:
            self.rtvi.close()
            await self.peer.close()


async def negotiate(sdp, backend):
    """Start a standalone audio peer without an HTTP server."""
    call = Call(backend)
    try:
        answer = await call.answer(sdp)
    except BaseException:
        await call.close()
        raise
    return answer["sdp"], call.task


def candidate(item, mids):
    if not isinstance(item, dict):
        raise web.HTTPBadRequest()
    value = item.get("candidate")
    if value == "":
        return None
    mid = item.get("sdp_mid", item.get("sdpMid"))
    index = item.get("sdp_mline_index", item.get("sdpMLineIndex"))
    if (
        not isinstance(value, str)
        or len(value) > 2048
        or type(index) is not int
        or not 0 <= index < len(mids)
        or mid != mids[index]
    ):
        raise ValueError
    ice = candidate_from_sdp(value.removeprefix("candidate:"))
    ice.sdpMid, ice.sdpMLineIndex = mid, index
    return ice


@web.middleware
async def local_only(request, handler):
    port = request.transport.get_extra_info("sockname")[1]
    allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}
    origin = request.headers.get("Origin")
    if request.host not in allowed or (
        origin is not None and origin != f"http://{request.host}"
    ):
        raise web.HTTPForbidden()
    # Only a same-origin browser page may use the old text/plain form.
    if request.path == "/offer" and not origin:
        raise web.HTTPForbidden()
    try:
        return await handler(request)
    except TimeoutError as exc:
        raise web.HTTPRequestTimeout() from exc
    except (
        ValueError,
        InvalidStateError,
        OperationError,
        AssertionError,
        IndexError,
        KeyError,
        RecursionError,
    ) as exc:
        raise web.HTTPBadRequest(text="Invalid WebRTC signaling") from exc


def create_app(backend, *, max_peers=16, mode="external", realtime=None):
    if realtime is not None:
        mode = "realtime"
    elif mode not in {"external", "live", "mock"}:
        raise ValueError("Invalid backend mode")
    html = Path(__file__).with_name("webrtc.html").read_text(encoding="utf-8")
    html = html.replace('data-mode="external"', f'data-mode="{mode}"', 1)
    calls = {}

    def finished(call, task):
        calls.pop(call.id, None)
        if not task.cancelled() and task.exception() is not None:
            logging.getLogger(__name__).warning(
                "WebRTC call ended (%s)", type(task.exception()).__name__
            )

    async def offer(request):
        legacy = request.path == "/offer"
        if legacy:
            data = {"sdp": (await request.read()).decode(), "type": "offer"}
        else:
            if request.content_type != "application/json":
                raise web.HTTPUnsupportedMediaType()
            data = json.loads(await request.read())
        if not isinstance(data, dict):
            raise web.HTTPBadRequest()
        key = data.get("pc_id")
        if key is not None and not isinstance(key, str):
            raise web.HTTPBadRequest()
        call = calls.get(key)
        if request.method != "POST" and not call:
            raise web.HTTPNotFound()
        if call and call.stopped.is_set():
            raise web.HTTPConflict()
        if request.method == "DELETE":
            async with call.lock:
                await call.close()
            return web.Response(status=204)
        if request.method == "PATCH":
            items = data.get("candidates")
            if not isinstance(items, list) or len(items) > 64:
                raise web.HTTPBadRequest()
            async with asyncio.timeout(SIGNAL_TIMEOUT), call.lock:
                if call.candidates + len(items) > 128:
                    raise web.HTTPTooManyRequests()
                candidates = [candidate(item, call.mids) for item in items]
                call.candidates += len(items)
                for ice in candidates:
                    await call.peer.addIceCandidate(ice)
            return web.json_response({"status": "success"})

        sdp = data.get("sdp")
        restart = data.get("restart_pc")
        if (
            data.get("type") != "offer"
            or not isinstance(sdp, str)
            or not sdp.startswith("v=0")
            or sum(line.startswith("m=") for line in sdp.splitlines()) > 8
            or (restart is not None and not isinstance(restart, bool))
        ):
            raise web.HTTPBadRequest()
        if call and call.lock.locked():
            raise web.HTTPConflict()
        if call and restart:
            await call.close()
            call = None
        # A stale client ID is only a lookup hint. New peers always get a
        # server-issued ID, including after a full restart.
        if not call:
            if len(calls) >= max_peers:
                raise web.HTTPServiceUnavailable()
            call = Call(backend)
            calls[call.id] = call
        async with call.lock:
            try:
                answer = await call.answer(sdp)
            except BaseException:
                calls.pop(call.id, None)
                await call.close()
                raise
            if key != call.id:
                call.task.add_done_callback(lambda task: finished(call, task))
        if legacy:
            return web.Response(text=answer["sdp"], content_type="application/sdp")
        return web.json_response(answer)

    async def page(request):
        return web.Response(
            text=html,
            content_type="text/html",
            headers={
                "Cache-Control": "no-store",
                "X-Frame-Options": "DENY",
                "Content-Security-Policy": "frame-ancestors 'none'; connect-src 'self'; object-src 'none'; base-uri 'none'",
                "Permissions-Policy": "camera=(), microphone=(self)",
            },
        )

    def asset(path, content_type):
        async def serve(request):
            return web.FileResponse(
                path,
                headers={"Content-Type": content_type, "Cache-Control": "no-store"},
            )

        return serve

    async def shutdown(_):
        await asyncio.gather(*(call.close() for call in calls.values()))

    app = web.Application(client_max_size=65536, middlewares=[local_only])
    app.router.add_get("/", page)
    app.router.add_get("/bloodstream.wasm", asset(WASM, "application/wasm"))
    for script in ("voice-monitor.js", "booking.js"):
        app.router.add_get(
            "/" + script, asset(Path(__file__).with_name(script), "text/javascript")
        )
    if realtime is not None:
        realtime.install(app)
        return app
    for path, methods in (
        ("/offer", ["POST"]),
        ("/api/offer", ["POST", "PATCH", "DELETE"]),
    ):
        for method in methods:
            app.router.add_route(method, path, offer)
    app.on_cleanup.append(shutdown)
    return app


async def run(args):
    runner = web.AppRunner(
        create_app(
            args.backend,
            mode=getattr(args, "voice_mode", "external"),
            realtime=getattr(args, "direct", None),
        ),
        access_log=None,
    )
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", args.port).start()
        if ready := getattr(args, "ready", None):
            ready()
        else:
            print(f"Open http://127.0.0.1:{args.port}/", flush=True)
        await asyncio.Event().wait()
    finally:
        await runner.cleanup()
