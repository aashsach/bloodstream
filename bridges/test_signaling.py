"""Local WebRTC signaling against real aiortc peers and a synthetic backend."""

import asyncio
import unittest
from unittest.mock import patch

from aiohttp.test_utils import TestClient, TestServer
from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription

from . import webrtc

API = "/api/offer"


class SignalingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.active = set()
        self.sessions = asyncio.Queue()

        async def relay(url, source, play, clear, **kwargs):
            self.active.add(source)
            try:
                async for block in source:
                    if block:
                        await self.sessions.put((source, kwargs))
                        await asyncio.Event().wait()
            finally:
                self.active.remove(source)

        self.enterContext(patch.object(webrtc, "bridge", relay))
        self.client = TestClient(TestServer(webrtc.create_app("fixture", max_peers=2)))
        self.addAsyncCleanup(self.client.close)
        await self.client.start_server()
        self.origin = str(self.client.make_url("/")).rstrip("/")

    def peer(self):
        peer = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        self.addAsyncCleanup(peer.close)
        peer.addTrack(webrtc.Speaker())
        return peer

    async def post(self, peer, **extra):
        await peer.setLocalDescription(await peer.createOffer())
        data = {"type": "offer", "sdp": peer.localDescription.sdp, **extra}
        response = await self.client.post(API, json=data)
        self.assertEqual(response.status, 200, await response.text())
        answer = await response.json()
        self.assertEqual(answer["type"], "answer")
        await peer.setRemoteDescription(RTCSessionDescription(answer["sdp"], "answer"))
        return answer["pc_id"]

    async def test_multi_peer_and_renegotiation(self):
        a, b = self.peer(), self.peer()
        a.createDataChannel("chat")
        a.addTransceiver("video", direction="recvonly")
        aid, bid = await asyncio.gather(self.post(a), self.post(b))
        self.assertNotEqual(aid, bid)
        self.assertEqual(a.getTransceivers()[1].currentDirection, "inactive")
        sessions = [await asyncio.wait_for(self.sessions.get(), 5) for _ in range(2)]
        self.assertEqual(len(self.active), 2)
        self.assertEqual(sum(info["events"] is not None for _, info in sessions), 1)
        self.assertEqual(await self.post(a, pc_id=aid), aid)
        self.assertEqual(len(self.active), 2)
        blocked = await self.client.post(
            API, json={"type": "offer", "sdp": b.localDescription.sdp}
        )
        self.assertEqual(blocked.status, 503)
        self.assertEqual(
            (await self.client.delete(API, json={"pc_id": aid})).status, 204
        )
        self.assertEqual(len(self.active), 1)
        self.assertEqual(
            (await self.client.delete(API, json={"pc_id": aid})).status, 404
        )
        self.assertEqual(
            (
                await self.client.patch(API, json={"pc_id": bid, "candidates": []})
            ).status,
            200,
        )
        await self.client.close()
        self.assertFalse(self.active)

    async def test_trickle_candidates(self):
        peer = self.peer()
        await peer.setLocalDescription(await peer.createOffer())
        lines = peer.localDescription.sdp.splitlines()
        raw = next(line[2:] for line in lines if line.startswith("a=candidate:"))
        initial = (
            "\r\n".join(
                line
                for line in lines
                if not line.startswith(("a=candidate:", "a=end-of-candidates"))
            )
            + "\r\n"
        )
        response = await self.client.post(API, json={"type": "offer", "sdp": initial})
        answer = await response.json()
        key = answer["pc_id"]

        async def send(items):
            return await self.client.patch(
                API, json={"pc_id": key, "candidates": items}
            )

        item = {"candidate": raw, "sdp_mid": "0", "sdp_mline_index": 0}
        for bad in (
            {"candidate": "bad"},
            {"sdp_mid": "wrong"},
            {"sdp_mline_index": -1},
        ):
            self.assertEqual((await send([{**item, **bad}])).status, 400)
        self.assertEqual(await (await send([item])).json(), {"status": "success"})
        end = {"candidate": "", "sdpMid": "0", "sdpMLineIndex": 0}
        self.assertEqual((await send([end])).status, 200)
        await peer.setRemoteDescription(RTCSessionDescription(answer["sdp"], "answer"))
        await asyncio.wait_for(self.sessions.get(), 5)
        await peer.close()
        async with asyncio.timeout(3):
            while self.active:
                await asyncio.sleep(0.01)
        self.assertEqual((await send([])).status, 404)

    async def test_restart_creates_fresh_peer(self):
        old = await self.post(self.peer())
        await asyncio.wait_for(self.sessions.get(), 5)
        new = await self.post(self.peer(), pc_id=old, restart_pc=True)
        self.assertNotEqual(old, new)
        await asyncio.wait_for(self.sessions.get(), 5)
        self.assertEqual(len(self.active), 1)
        self.assertEqual(
            (await self.client.delete(API, json={"pc_id": old})).status, 404
        )

    async def test_legacy_offer_and_origin(self):
        peer = self.peer()
        await peer.setLocalDescription(await peer.createOffer())
        sdp = peer.localDescription.sdp
        self.assertEqual((await self.client.post("/offer", data=sdp)).status, 403)
        response = await self.client.post(
            "/offer", headers={"Origin": self.origin}, data=sdp
        )
        self.assertEqual(response.content_type, "application/sdp")
        await peer.setRemoteDescription(
            RTCSessionDescription(await response.text(), "answer")
        )
        await asyncio.wait_for(self.sessions.get(), 5)

    async def test_reject_bad_requests(self):
        self.assertEqual(
            (
                await self.client.post(
                    API, headers={"Origin": "https://other.test"}, json={}
                )
            ).status,
            403,
        )
        self.assertEqual(
            (await self.client.get("/", headers={"Host": "fake.test"})).status, 403
        )
        self.assertEqual((await self.client.post(API, data="{}")).status, 415)
        self.assertEqual(
            (await self.client.post(API, json={"sdp": "s" * 66000})).status, 413
        )
        for data in (
            [],
            {},
            {"type": "answer"},
            {"type": "offer", "sdp": "v=0\r\n"},
            {"pc_id": []},
        ):
            self.assertEqual((await self.client.post(API, json=data)).status, 400)
        self.assertEqual(
            (await self.client.patch(API, json={"pc_id": "missing"})).status, 404
        )
        self.assertFalse(self.active)

    async def test_stale_id_and_abandoned_handshake(self):
        peer = self.peer()
        await peer.setLocalDescription(await peer.createOffer())
        data = {"sdp": peer.localDescription.sdp, "type": "offer", "pc_id": "stale-id"}
        with patch.object(webrtc, "CONNECT_TIMEOUT", 0.05):
            response = await self.client.post(API, json=data)
            key = (await response.json())["pc_id"]
            self.assertNotEqual(key, data["pc_id"])
            async with asyncio.timeout(2):
                while True:
                    await asyncio.sleep(0.02)
                    status = (
                        await self.client.patch(
                            API, json={"pc_id": key, "candidates": []}
                        )
                    ).status
                    if status == 404:
                        break
        self.assertTrue(self.sessions.empty())
