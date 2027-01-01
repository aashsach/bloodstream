"""Loopback provider gateway. Each buffered call owns one native worker."""

import asyncio
import json
import os
import secrets
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from aiohttp import WSMsgType, web
from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

BINARY = Path(__file__).resolve().parents[1] / "bloodstream"
PROVIDERS = {
    "transcribe": {"deepgram", "openai"},
    "chat": {"openai"},
    "speak": {"openai", "cartesia", "elevenlabs"},
}
MEDIA = {
    "transcribe": "text/plain",
    "chat": "application/json",
    "speak": "application/octet-stream",
}


class DirectConnection(connect):
    # Do not forward provider credentials on a redirect.
    def process_redirect(self, exc):
        return exc


def deepgram_url():
    base = urlsplit(os.getenv("DEEPGRAM_BASE_URL", "https://api.deepgram.com/v1"))
    if not base.hostname or base.username is not None or base.query or base.fragment:
        raise ValueError("Invalid Deepgram base")
    if base.scheme == "https":
        scheme = "wss"
    elif base.scheme == "http" and base.hostname == "127.0.0.1" and base.port:
        scheme = "ws"
    else:
        raise ValueError("Expected HTTPS or loopback")
    query = urlencode(
        {
            "model": os.getenv("DEEPGRAM_MODEL", "nova-3"),
            "encoding": "linear16",
            "channels": 1,
            "sample_rate": 16000,
            "interim_results": "true",
            "smart_format": "true",
        }
    )
    return f"{scheme}://{base.netloc}{base.path.rstrip('/')}/listen?{query}"


async def relay(client, upstream):
    finishing = False

    async def upload():
        nonlocal finishing
        total = 0
        async for msg in client:
            if msg.type == WSMsgType.BINARY and len(msg.data) == 640:
                total += len(msg.data)
                if total > 1920000:
                    raise ValueError("Audio limit")
                await upstream.send(msg.data)
            elif msg.type == WSMsgType.TEXT and msg.data == "finish" and total:
                finishing = True
                await upstream.send('{"type":"CloseStream"}')
                # A disconnect during the drain cancels the provider connection.
                await client.receive()
                break
            else:
                raise ValueError("Invalid frame")
        raise ConnectionError("Input closed")

    async def download():
        async for message in upstream:
            event = json.loads(message)
            if event["type"] == "Results":
                alternative = event["channel"]["alternatives"][0]
                text = alternative["transcript"]
                words = [
                    {k: word[k] for k in ("word", "start", "end", "confidence")}
                    for word in alternative.get("words", [])
                ]
                final = event["is_final"]
                if not isinstance(text, str) or not isinstance(final, bool):
                    raise ValueError("Malformed transcript")
                await client.send_json(
                    {
                        "text": text,
                        "final": final,
                        "words": words,
                        "speechFinal": event.get("speech_final") is True,
                    }
                )
            elif event["type"] == "Error":
                raise ValueError("Provider failure")
        if not finishing:
            raise ConnectionError("Upstream closed early")
        await client.send_str("done")

    tasks = [asyncio.create_task(upload()), asyncio.create_task(download())]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def application(token, origin, binary=BINARY):
    if (
        not 24 <= len(token) <= 1024
        or not token.isascii()
        or not token.isprintable()
        or " " in token
    ):
        raise ValueError(
            "Use a local access token of 24–1024 printable ASCII characters without spaces"
        )
    if not origin.startswith(("http://", "https://")) or "*" in origin:
        raise ValueError("Set BLOODSTREAM_GATEWAY_ORIGIN to one browser origin")
    slots = asyncio.Semaphore(4)

    @web.middleware
    async def guard(request, handler):
        incoming = request.headers.get("Origin")
        if incoming is not None and incoming != origin:
            raise web.HTTPForbidden()
        if request.query_string:
            raise web.HTTPBadRequest()
        if request.method == "OPTIONS":
            return web.Response(
                headers={
                    "Access-Control-Allow-Methods": "POST",
                    "Access-Control-Allow-Headers": "Authorization, Content-Type",
                }
            )
        if slots.locked():
            raise web.HTTPTooManyRequests()
        async with slots:
            return await handler(request)

    async def headers(request, response):
        response.headers["Cache-Control"] = "no-store"
        if request.headers.get("Origin") == origin:
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers["Vary"] = "Origin"

    async def buffered(request):
        auth = request.headers.get("Authorization", "")
        if not secrets.compare_digest(auth.encode(), f"Bearer {token}".encode()):
            raise web.HTTPUnauthorized()
        op, provider = request.match_info["op"], request.match_info["provider"]
        if provider not in PROVIDERS.get(op, set()):
            raise web.HTTPNotFound()
        if not os.getenv(provider.upper() + "_API_KEY"):
            raise web.HTTPServiceUnavailable()
        env = {
            name: value
            for name, value in os.environ.items()
            if name.startswith(provider.upper() + "_")
            or name in {"PATH", "HOME", "TMPDIR", "SSL_CERT_FILE", "SSL_CERT_DIR"}
        }
        if op == "transcribe":
            env["BLOODSTREAM_STT"] = provider
        elif op == "speak":
            env["BLOODSTREAM_TTS"] = provider
        try:
            async with asyncio.timeout(65):
                data = await request.read()
                if not data or (op == "transcribe" and len(data) % 2):
                    raise web.HTTPBadRequest()
                process = await asyncio.create_subprocess_exec(
                    binary,
                    "provider",
                    op,
                    env=env,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                try:
                    output, _ = await process.communicate(data)
                finally:
                    if process.returncode is None:
                        process.kill()
                        await process.wait()
        except TimeoutError:
            raise web.HTTPGatewayTimeout() from None
        if process.returncode or not output:
            raise web.HTTPBadGateway()
        return web.Response(body=output, content_type=MEDIA[op])

    async def live(request):
        ws = web.WebSocketResponse(max_msg_size=1024, compress=False)
        await ws.prepare(request)
        try:
            auth = await ws.receive(timeout=5)
            if auth.type != WSMsgType.TEXT or not secrets.compare_digest(
                auth.data.encode(), token.encode()
            ):
                await ws.close(code=1008)
                return ws
            key = os.getenv("DEEPGRAM_API_KEY")
            if not key:
                raise ValueError("Missing provider")
            async with (
                asyncio.timeout(80),
                DirectConnection(
                    deepgram_url(),
                    additional_headers={"Authorization": "Token " + key},
                    proxy=None,
                    close_timeout=2,
                    compression=None,
                ) as upstream,
            ):
                await ws.send_str("ready")
                await relay(ws, upstream)
        except (
            WebSocketException,
            OSError,
            TimeoutError,
            ValueError,
            TypeError,
            KeyError,
            IndexError,
        ):
            await ws.close(code=1011)
        return ws

    app = web.Application(middlewares=[guard], client_max_size=1920001)
    app.on_response_prepare.append(headers)
    app.router.add_post("/api/{op}/{provider}", buffered)
    app.router.add_get("/api/live/deepgram", live)
    return app


async def run(args):
    token = os.getenv("BLOODSTREAM_TOKEN") or secrets.token_urlsafe(24)
    origin = os.getenv("BLOODSTREAM_GATEWAY_ORIGIN", "http://127.0.0.1:8080")
    if not BINARY.is_file():
        raise ValueError("Run blood build --release first")
    runner = web.AppRunner(
        application(token, origin), handler_cancellation=True, access_log=None
    )
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", args.port).start()
        print(
            f"Provider gateway http://127.0.0.1:{args.port} for {origin}. Live requests may incur charges."
        )
        if not os.getenv("BLOODSTREAM_TOKEN"):
            print(f"Local access code: {token}", flush=True)
        await asyncio.Event().wait()
    finally:
        await runner.cleanup()
