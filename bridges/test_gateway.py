"""Exercise the SDK, gateway, native workers and provider protocols on loopback."""

import asyncio
import json
import os
from pathlib import Path
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from aiohttp import WSMsgType, web
from aiohttp.test_utils import TestClient, TestServer

from .gateway import application

ROOT = Path(__file__).resolve().parents[1]
TOKEN = "fixture-access-code-123456"
ORIGIN = "http://127.0.0.1:8080"


class GatewayTest(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.requests = []
        self.smoke = False
        providers = web.Application()
        providers.router.add_get("/v1/listen", self.live)
        providers.router.add_post("/{route:.*}", self.provider)
        upstream = TestServer(providers)
        await upstream.start_server()
        self.addAsyncCleanup(upstream.close)
        base = str(upstream.make_url("/v1"))
        env = {"PATH": os.environ["PATH"]}
        for name in ("OPENAI", "DEEPGRAM", "ELEVENLABS", "CARTESIA"):
            env[name + "_API_KEY"] = "fixture-" + name
            env[name + "_BASE_URL"] = base
        self.enterContext(patch.dict(os.environ, env, clear=True))
        self.client = TestClient(TestServer(application(TOKEN, ORIGIN)))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def live(self, request):
        self.assertEqual(request.headers["Authorization"], "Token fixture-DEEPGRAM")
        self.assertEqual(request.query["sample_rate"], "16000")
        self.assertEqual(request.query["interim_results"], "true")
        self.assertEqual(request.query["encoding"], "linear16")
        self.assertEqual(request.query["model"], "nova-3")
        self.requests.append("live")
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        async for msg in ws:
            if msg.type == WSMsgType.BINARY:
                self.assertEqual(len(msg.data), 640)
                final = False
            else:
                self.assertEqual(json.loads(msg.data), {"type": "CloseStream"})
                final = True
            await ws.send_json(
                {
                    "type": "Results",
                    "is_final": final,
                    "speech_final": final,
                    "channel": {
                        "alternatives": [
                            {
                                "transcript": ("ocean" if self.smoke else "hello")
                                if final
                                else "hel",
                                "words": [
                                    {
                                        "word": "hello",
                                        "start": 0.0,
                                        "end": 0.2,
                                        "confidence": 0.9,
                                    }
                                ],
                            }
                        ]
                    },
                }
            )
            if final:
                break
        return ws

    async def provider(self, request):
        path = request.path
        self.requests.append(path)
        auth = request.headers.get("Authorization")
        if path == "/v1/listen":
            self.assertEqual(auth, "Token fixture-DEEPGRAM")
            data = await request.read()
            self.assertEqual(data[:4], b"RIFF")
            self.assertEqual(len(data), 684)
            if self.smoke:
                return web.json_response(
                    {
                        "results": {
                            "channels": [{"alternatives": [{"transcript": "ocean"}]}]
                        }
                    }
                )
            return web.json_response(
                {"results": {"channels": [{"alternatives": [{"transcript": "hello"}]}]}}
            )
        if path == "/v1/audio/transcriptions":
            self.assertEqual(auth, "Bearer fixture-OPENAI")
            self.assertIn(b"RIFF", await request.read())
            return web.json_response({"text": "hello"})
        body = await request.json()
        if path == "/v1/chat/completions":
            self.assertEqual(auth, "Bearer fixture-OPENAI")
            self.assertEqual(
                body["messages"][0], {"role": "system", "content": "Find books"}
            )
            self.assertEqual(
                body["tools"][0]["function"]["parameters"]["type"], "object"
            )
            last = body["messages"][-1]
            if last["role"] == "user":
                self.assertEqual(last["content"], "hello")
                msg = {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "type": "function",
                            "id": "a1",
                            "function": {
                                "name": "find",
                                "arguments": '{"title":"Dune"}',
                            },
                        }
                    ],
                }
                reason = "tool_calls"
            else:
                self.assertEqual(
                    last, {"role": "tool", "content": "shelf 2", "tool_call_id": "a1"}
                )
                self.assertEqual(body["messages"][-2]["tool_calls"][0]["id"], "a1")
                msg = {"role": "assistant", "content": "On shelf 2"}
                reason = "stop"
            return web.json_response(
                {"choices": [{"finish_reason": reason, "message": msg}]}
            )
        if path == "/v1/tts/bytes":
            self.assertEqual(auth, "Bearer fixture-CARTESIA")
            self.assertIn("ocean" if self.smoke else "On shelf 2", body["transcript"])
        elif path.startswith("/v1/text-to-speech/"):
            self.assertEqual(request.headers["xi-api-key"], "fixture-ELEVENLABS")
            self.assertIn("ocean" if self.smoke else "Hi", body["text"])
        else:
            self.assertEqual(path, "/v1/audio/speech")
            self.assertEqual(auth, "Bearer fixture-OPENAI")
            self.assertEqual(body["input"], "Hi")
        if self.smoke:
            return web.Response(body=bytes(960), content_type="audio/pcm")
        return web.Response(body=b"\x01\x00\x02\x00", content_type="audio/pcm")

    async def test_guard(self):
        path = "/api/chat/openai"
        response = await self.client.post(path)
        self.assertEqual(response.status, 401)
        response = await self.client.post(
            path,
            headers={
                "Origin": "https://other.example",
                "Authorization": "Bearer " + TOKEN,
            },
        )
        self.assertEqual(response.status, 403)
        response = await self.client.options(path, headers={"Origin": ORIGIN})
        self.assertEqual(response.headers["Access-Control-Allow-Origin"], ORIGIN)
        response = await self.client.post(
            "/api/speak/unknown", headers={"Authorization": "Bearer " + TOKEN}
        )
        self.assertEqual(response.status, 404)
        ws = await self.client.ws_connect("/api/live/deepgram")
        await ws.send_str("wrong")
        await ws.receive()
        self.assertEqual(ws.close_code, 1008)
        self.assertEqual(self.requests, [])

    async def test_sdk(self):
        await self.node("sdk/check-gateway.mjs")

    async def test_live_check_against_fixtures(self):
        self.smoke = True
        await self.node("examples/wasm/check-live.mjs", "--live")
        self.assertEqual(len(self.requests), 4)

    async def node(self, *args):
        # The Node client receives only the local access code.
        process = await asyncio.create_subprocess_exec(
            "node",
            *args,
            cwd=ROOT,
            env={
                "PATH": os.environ["PATH"],
                "BLOODSTREAM_GATEWAY_URL": str(self.client.make_url("/")),
                "BLOODSTREAM_TOKEN": TOKEN,
            },
        )
        try:
            self.assertEqual(await asyncio.wait_for(process.wait(), 20), 0)
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
