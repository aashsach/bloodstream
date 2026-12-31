"""Loopback-only SDP exchange. Media and data channels go directly to OpenAI."""

import asyncio
import json
import os
import re
import secrets
import time
from urllib.parse import urlsplit

from aiohttp import ClientError, ClientSession, ClientTimeout, FormData, web

CALLS = "https://api.openai.com/v1/realtime/calls"


def session_config():
    vad = os.getenv("OPENAI_REALTIME_VAD", "server_vad")
    if vad not in {"semantic_vad", "server_vad"}:
        raise ValueError("OPENAI_REALTIME_VAD must be semantic_vad or server_vad")
    return {
        "type": "realtime",
        "model": os.getenv("OPENAI_REALTIME_MODEL", "gpt-realtime-2.1"),
        "output_modalities": ["audio"],
        "instructions": "Give short spoken answers. Let the user interrupt.",
        "audio": {
            "input": {
                "transcription": {
                    "model": os.getenv(
                        "OPENAI_STREAM_STT_MODEL", "gpt-4o-mini-transcribe"
                    )
                },
                "turn_detection": {
                    "type": vad,
                    "create_response": True,
                    "interrupt_response": True,
                },
            },
            "output": {"voice": os.getenv("OPENAI_REALTIME_VOICE", "marin")},
        },
    }


class Realtime:
    """Authorize one direct call at a time. Never return upstream errors or IDs."""

    def __init__(self, key):
        if not key or not key.isascii() or not key.isprintable() or " " in key:
            raise ValueError("Set OPENAI_API_KEY before using --realtime")
        self._headers = {"Authorization": f"Bearer {key}"}
        self._session = json.dumps(session_config())
        self.code = secrets.token_urlsafe(15)
        self.deadline = time.monotonic() + 1800
        self._active = None
        self._lock = asyncio.Lock()

    def install(self, app):
        app.router.add_post("/api/realtime", self.exchange)
        app.router.add_delete("/api/realtime", self.exchange)
        app.on_cleanup.append(self.cleanup)

    async def cleanup(self, _app):
        async with self._lock:
            if self._active:
                await self._hangup()

    async def _hangup(self):
        _, call = self._active
        try:
            async with (
                ClientSession(timeout=ClientTimeout(total=4)) as client,
                client.post(
                    f"{CALLS}/{call}/hangup",
                    headers=self._headers,
                    allow_redirects=False,
                ) as response,
            ):
                # A peer may already have closed via WebRTC.
                if response.status not in {200, 202, 204, 404, 410}:
                    raise web.HTTPBadGateway()
        except (ClientError, TimeoutError) as exc:
            raise web.HTTPBadGateway() from exc
        finally:
            self._active = None

    async def exchange(self, request):
        # Origin alone cannot authenticate a local process.
        auth = request.headers.get("Authorization", "")
        if (
            request.headers.get("Origin") != f"http://{request.host}"
            or not auth.isascii()
            or not secrets.compare_digest(auth, f"Bearer {self.code}")
        ):
            raise web.HTTPForbidden()
        if request.content_type != "application/json":
            raise web.HTTPUnsupportedMediaType()
        data = await request.json()
        if not isinstance(data, dict):
            raise web.HTTPBadRequest()
        async with self._lock:
            if request.method == "DELETE":
                if not self._active or self._active[0] != data.get("pc_id"):
                    raise web.HTTPNotFound()
                await self._hangup()
                return web.Response(status=204)
            if time.monotonic() >= self.deadline:
                raise web.HTTPGone()
            if self._active:
                raise web.HTTPConflict()
            sdp = data.get("sdp")
            if (
                set(data) != {"sdp", "type"}
                or data["type"] != "offer"
                or not isinstance(sdp, str)
                or not sdp.startswith("v=0\r\n")
                or sorted(
                    line.split(" ")[0]
                    for line in sdp.splitlines()
                    if line.startswith("m=")
                )
                != ["m=application", "m=audio"]
            ):
                raise web.HTTPBadRequest()
            answer, call = await self._create(sdp)
            local = secrets.token_urlsafe(24)
            self._active = local, call
            if request.transport is None or request.transport.is_closing():
                await self._hangup()
                raise web.HTTPBadRequest()
            return web.json_response(
                {"type": "answer", "sdp": answer, "pc_id": local},
                headers={"Cache-Control": "no-store"},
            )

    async def _create(self, sdp):
        form = FormData()
        form.add_field("sdp", sdp, content_type="application/sdp")
        form.add_field("session", self._session, content_type="application/json")
        try:
            async with (
                ClientSession(timeout=ClientTimeout(total=12)) as client,
                client.post(
                    CALLS, data=form, headers=self._headers, allow_redirects=False
                ) as response,
            ):
                if response.status not in {200, 201}:
                    raise web.HTTPBadGateway()
                # Never follow a Location or an arbitrary URL supplied by a user.
                path = urlsplit(response.headers.get("Location", "")).path
                match = re.fullmatch(r"/v1/realtime/calls/([A-Za-z0-9_-]+)", path)
                if not match:
                    raise web.HTTPBadGateway()
                raw = bytearray()
                async for chunk in response.content.iter_chunked(8192):
                    raw.extend(chunk)
                    if len(raw) > 65536:
                        break
        except (ClientError, TimeoutError) as exc:
            raise web.HTTPBadGateway() from exc
        if len(raw) > 65536 or not raw.startswith(b"v=0\r\n") or not raw.isascii():
            self._active = None, match[1]
            await self._hangup()
            raise web.HTTPBadGateway()
        return raw.decode(), match[1]
