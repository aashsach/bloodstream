"""Twilio bidirectional Media Streams, behind a TLS-terminating reverse proxy."""

import asyncio
import base64
import json
import os
from http import HTTPStatus
from urllib.parse import urlsplit

from twilio.request_validator import RequestValidator
from websockets.asyncio.server import serve

from .client import bridge, decode_mulaw, encode_mulaw


def authenticate(public_url, token):
    uri = urlsplit(public_url)
    if (
        uri.scheme != "https"
        or not uri.hostname
        or uri.query
        or uri.fragment
        or uri.username
        or uri.password
        or not token
    ):
        raise ValueError(
            "Set a fixed HTTPS callback URL without query parameters and a Twilio auth token"
        )
    validator = RequestValidator(token)

    def check(connection, request):
        signatures = request.headers.get_all("X-Twilio-Signature")
        if (
            request.path != uri.path
            or len(signatures) != 1
            or not validator.validate(public_url, {}, signatures[0])
        ):
            return connection.respond(
                HTTPStatus.FORBIDDEN, "Invalid stream signature\n"
            )

    return check


async def call(socket, backend):
    async with asyncio.timeout(10):
        event = json.loads(await socket.recv())
        if event["event"] == "connected":
            event = json.loads(await socket.recv())
        if event["event"] != "start":
            raise ValueError("Expected Twilio start")
        start = event["start"]
        ident = start["streamSid"]
        if not ident or start["mediaFormat"] != {
            "encoding": "audio/x-mulaw",
            "sampleRate": 8000,
            "channels": 1,
        }:
            raise ValueError("Expected a mono 8 kHz PCMU stream")

    async def inbound():
        async for data in socket:
            packet = json.loads(data)
            if packet.get("streamSid") != ident:
                raise ValueError("Twilio stream identity changed")
            if packet["event"] == "stop":
                return
            if packet["event"] == "media":
                audio = base64.b64decode(packet["media"]["payload"], validate=True)
                yield decode_mulaw(audio)

    async def play(pcm):
        payload = base64.b64encode(encode_mulaw(pcm)).decode("ascii")
        await socket.send(
            json.dumps(
                {"event": "media", "streamSid": ident, "media": {"payload": payload}}
            )
        )

    async def clear():
        await socket.send(json.dumps({"event": "clear", "streamSid": ident}))

    await bridge(backend, inbound(), play, clear)


async def run(args):
    check = authenticate(
        os.environ["TWILIO_CALLBACK_URL"], os.environ["TWILIO_AUTH_TOKEN"]
    )
    done = asyncio.Event()
    active = asyncio.Lock()

    async def handle(socket):
        if active.locked() or done.is_set():
            return await socket.close(1013, "busy")
        async with active:
            try:
                await call(socket, args.backend)
            finally:
                done.set()

    async with serve(
        handle,
        "127.0.0.1",
        args.port,
        process_request=check,
        max_size=16384,
        compression=None,
        close_timeout=2,
    ):
        print(f"Twilio proxy target ws://127.0.0.1:{args.port}", flush=True)
        await done.wait()
