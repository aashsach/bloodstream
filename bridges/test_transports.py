"""Local synthetic calls only. Build ./bloodstream and install all bridge extras."""

import asyncio
import base64
import json
import math
import os
import struct
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription
from twilio.request_validator import RequestValidator
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from websockets.exceptions import InvalidStatus

from . import client, livekit, phone, twilio, webrtc

ROOT = Path(__file__).resolve().parents[1]
TONE = b"".join(
    struct.pack("<h", round(12000 * math.sin(i * math.pi / 24))) for i in range(480)
)
LOUD = client.encode_mulaw(TONE)
QUIET = bytes([255]) * 160


def address(server):
    return f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"


def rtp(seq, payload=LOUD):
    return struct.pack("!BBHII", 128, 0, seq, seq * 160, 111) + payload


class BridgeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch.dict(os.environ, {"BLOODSTREAM_TOKEN": "fixture"}))

    async def mock_server(self):
        proc = await asyncio.create_subprocess_exec(
            os.getenv("BLOODSTREAM_BIN", ROOT / "bloodstream"),
            "stream-mock",
            "--vad",
            env={"BLOODSTREAM_PORT": "0", "BLOODSTREAM_TOKEN": "fixture"},
            stdout=asyncio.subprocess.PIPE,
        )

        async def cleanup():
            if proc.returncode is None:
                proc.kill()
            await proc.wait()

        self.addAsyncCleanup(cleanup)
        line = await asyncio.wait_for(proc.stdout.readline(), 3)
        self.assertTrue(line.startswith(b"Listening on ws://127.0.0.1:"))
        return line.decode().split()[-1]

    async def test_livekit_native_tracks(self):
        rtc = livekit.rtc
        mic, speaker = rtc.AudioSource(16000, 1), rtc.AudioSource(24000, 1)
        self.addAsyncCleanup(mic.aclose)
        self.addAsyncCleanup(speaker.aclose)
        inbound = rtc.LocalAudioTrack.create_audio_track("in", mic)
        outbound = rtc.LocalAudioTrack.create_audio_track("out", speaker)
        received = rtc.AudioStream(
            outbound, sample_rate=24000, num_channels=1, capacity=50
        )
        self.addAsyncCleanup(received.aclose)
        call = asyncio.create_task(
            livekit.audio(inbound, speaker, await self.mock_server())
        )
        self.addAsyncCleanup(self.stop, call)
        async with asyncio.timeout(4):
            for chunk in [LOUD] * 12 + [QUIET] * 32:
                await mic.capture_frame(
                    rtc.AudioFrame(client.decode_mulaw(chunk), 16000, 1, 320)
                )
            async for event in received:
                if max(map(abs, event.frame.data)) > 200:
                    break
            else:
                self.fail("Missing LiveKit reply")

    async def test_livekit_frames_and_interrupt(self):
        received = []

        async def server(ws):
            received.append(ws.request.headers.get("Authorization"))
            received.append(await ws.recv())
            await ws.send(TONE)
            await ws.send("turn_done")
            await ws.send("interrupted")

        async def events():
            for _ in range(2):
                yield SimpleNamespace(
                    frame=livekit.rtc.AudioFrame(bytes(320), 16000, 1, 160)
                )
            await asyncio.Event().wait()

        stream = Mock(aclose=AsyncMock())
        stream.__aiter__ = lambda _: events()
        source = Mock(capture_frame=AsyncMock())
        async with serve(server, "127.0.0.1", 0) as backend:
            with patch.object(livekit.rtc, "AudioStream", return_value=stream):
                await livekit.audio(None, source, address(backend))
        self.assertEqual(received, ["Bearer fixture", bytes(640)])
        source.capture_frame.assert_awaited_once()
        frame = source.capture_frame.await_args.args[0]
        self.assertEqual(
            (frame.sample_rate, frame.num_channels, bytes(frame.data)), (24000, 1, TONE)
        )
        source.clear_queue.assert_called_once()
        stream.aclose.assert_awaited_once()

    async def test_twilio_signed_upgrade_media_interrupt_stop(self):
        public = "https://voice.example.test/media"
        sig = RequestValidator("dummy").compute_signature(public, {})
        backend = await self.mock_server()

        async def handle(ws):
            await twilio.call(ws, backend)

        async with serve(
            handle, "127.0.0.1", 0, process_request=twilio.authenticate(public, "dummy")
        ) as server:
            url = address(server) + "/media"
            with self.assertRaises(InvalidStatus) as rejected:
                await connect(url, proxy=None)
            self.assertEqual(rejected.exception.response.status_code, 403)
            async with connect(
                url, additional_headers={"X-Twilio-Signature": sig}, proxy=None
            ) as ws:
                await ws.send(json.dumps({"event": "connected"}))
                media = {"encoding": "audio/x-mulaw", "sampleRate": 8000, "channels": 1}
                await ws.send(
                    json.dumps(
                        {
                            "event": "start",
                            "start": {"streamSid": "MZ1", "mediaFormat": media},
                        }
                    )
                )

                async def send(block):
                    payload = base64.b64encode(block).decode()
                    await ws.send(
                        json.dumps(
                            {
                                "event": "media",
                                "streamSid": "MZ1",
                                "media": {"payload": payload},
                            }
                        )
                    )

                for block in [LOUD] * 8 + [QUIET] * 26:
                    await send(block)
                first = json.loads(await asyncio.wait_for(ws.recv(), 3))
                self.assertEqual((first["event"], first["streamSid"]), ("media", "MZ1"))
                pcmu = base64.b64decode(first["media"]["payload"])
                self.assertEqual(len(pcmu), 160)
                self.assertNotEqual(pcmu, QUIET)
                for _ in range(6):
                    await send(LOUD)
                while (reply := json.loads(await asyncio.wait_for(ws.recv(), 3)))[
                    "event"
                ] == "media":
                    pass
                self.assertEqual(reply, {"event": "clear", "streamSid": "MZ1"})
                await ws.send(json.dumps({"event": "stop", "streamSid": "MZ1"}))
                await ws.wait_closed()

    async def test_webrtc_opus_roundtrip(self):
        peer = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        self.addAsyncCleanup(peer.close)
        speaker = webrtc.Speaker()
        for _ in range(15):
            await speaker.samples.put(TONE)
        peer.addTrack(speaker)
        await peer.setLocalDescription(await peer.createOffer())
        answer, call = await webrtc.negotiate(
            peer.localDescription.sdp, await self.mock_server()
        )
        self.addAsyncCleanup(self.stop, call)
        await peer.setRemoteDescription(RTCSessionDescription(answer, "answer"))
        self.assertIn("opus/48000", answer.lower())
        track = peer.getReceivers()[0].track
        for _ in range(130):
            frame = await asyncio.wait_for(track.recv(), 2)
            samples = memoryview(frame.planes[0]).cast("h")[: frame.samples * 2]
            if max(map(abs, samples)) > 200:
                break
        else:
            self.fail("No tone returned by the mock voice pipeline")
        await peer.close()
        await asyncio.wait_for(call, 3)

    async def stop(self, task):
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    def test_rtp_validation_and_wrap(self):
        session = phone.RTP(None, 4002)
        self.assertIsNone(session.decode(b"invalid"))
        self.assertIsNone(session.decode(rtp(1)[:-1]))
        self.assertIsNone(session.decode(b"\x80\x08" + rtp(1)[2:]))
        self.assertEqual(session.decode(rtp(65535)), client.decode_mulaw(LOUD))
        self.assertIsNone(session.decode(rtp(65535)))
        self.assertEqual(session.decode(rtp(0, QUIET)), bytes(640))
        self.assertIsNone(session.decode(rtp(65534)))

    async def test_sip_and_rtp_call(self):
        loop = asyncio.get_running_loop()
        pbx, caller, sip, audio = (self.enterContext(phone.udp(0)) for _ in range(4))
        dialog = phone.Dialog(sip, pbx.getsockname()[1], audio.getsockname()[1])
        task = asyncio.create_task(dialog.answer(audio, await self.mock_server()))
        self.addAsyncCleanup(self.stop, task)
        to = "<sip:bot@127.0.0.1>"

        async def request(method, code, body=""):
            seq = 2 if method == "BYE" else 1
            packet = (
                f"{method} sip:bot@127.0.0.1 SIP/2.0\r\n"
                f"Via: SIP/2.0/UDP 127.0.0.1:{pbx.getsockname()[1]};branch=z9hG4bK1\r\n"
                f"From: <sip:caller@127.0.0.1>;tag=fixture\r\nTo: {to}\r\n"
                f"Call-ID: fixture\r\nCSeq: {seq} {method}\r\n"
                f"Content-Type: application/sdp\r\nContent-Length: {len(body)}\r\n\r\n{body}"
            )
            await loop.sock_sendto(pbx, packet.encode(), sip.getsockname())
            if code:
                data, _ = await asyncio.wait_for(loop.sock_recvfrom(pbx, 4096), 2)
                self.assertTrue(data.startswith(f"SIP/2.0 {code} ".encode()), data)
                return data.decode()

        offer = (
            f"v=0\r\nc=IN IP4 127.0.0.1\r\nm=audio {caller.getsockname()[1]} RTP/AVP 0\r\n"
            "a=ptime:20\r\na=sendrecv\r\n"
        )
        await request("OPTIONS", 200)
        await request("INVITE", 488, offer.replace("127.0.0.1", "192.0.2.2"))
        await request("INVITE", 488, offer.replace("AVP 0", "AVP 8"))
        response = await request("INVITE", 200, offer)
        self.assertEqual(await request("INVITE", 200, offer), response)
        self.assertIn(f"m=audio {audio.getsockname()[1]} RTP/AVP 0", response)
        to = response.split("\r\nTo: ")[1].split("\r\n")[0]
        await request("ACK", None)
        for seq in range(10):
            await loop.sock_sendto(caller, rtp(seq), audio.getsockname())
        # Silence suppression on the gateway side should still close the VAD turn.
        packets = []
        for _ in range(2):
            packet, peer = await asyncio.wait_for(loop.sock_recvfrom(caller, 2048), 3)
            self.assertEqual(peer, audio.getsockname())
            self.assertEqual(len(packet), 172)
            self.assertNotEqual(packet[12:], QUIET)
            packets.append(struct.unpack_from("!BBHII", packet))
        (version, marker, seq, ts, source), second = packets
        self.assertEqual((version, marker), (128, 128))
        self.assertEqual(
            second, (128, 0, (seq + 1) % 65536, (ts + 160) % 2**32, source)
        )
        await request("BYE", 200)
        await asyncio.wait_for(task, 2)
