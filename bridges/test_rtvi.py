"""RTVI wire tests, including a real local DTLS/SCTP data channel."""

import asyncio
import json
import unittest
from datetime import datetime
from unittest.mock import Mock

from aiortc import RTCConfiguration, RTCPeerConnection
from pyee import EventEmitter

from .rtvi import LABEL, MAX_BUFFERED, MAX_WIRE_BYTES, RTVI, VERSION

STATS = {
    "type": "metrics",
    "turn": 1,
    "stt_ms": 3,
    "first_token_ms": 5,
    "first_audio_ms": 7,
    "total_ms": 245,
    "pcm_bytes": 11520,
    "interrupted": 0,
}


def request(kind, request_id="req", **data):
    return json.dumps(
        {"label": "rtvi-ai", "type": kind, "id": request_id, "data": data}
    )


class Channel(EventEmitter):
    readyState = "open"
    bufferedAmount = 0

    def __init__(self):
        super().__init__()
        self.packets = []

    def send(self, wire):
        self.packets.append(json.loads(wire))

    def close(self):
        self.readyState = "closed"
        self.emit("close")


class WireTests(unittest.TestCase):
    def setUp(self):
        self.channel = Channel()
        self.disconnect = Mock()
        self.rtvi = RTVI(self.disconnect)
        self.rtvi.attach(self.channel)
        self.packets = self.channel.packets
        self.addCleanup(self.rtvi.close)

    def client(self, kind, **data):
        self.channel.emit("message", request(kind, **data))

    def emit(self, kind, **data):
        self.rtvi.event({"type": kind, **data})

    def payloads(self, kind):
        return [packet.get("data") for packet in self.packets if packet["type"] == kind]

    def test_ready_and_version_negotiation(self):
        for version, expected in [("2.4.0", VERSION), ("1.4.0", "1.4.0")]:
            self.client("client-ready", request_id="hi", version=version)
            packet = self.packets[-1]
            self.assertEqual(packet["label"], "rtvi-ai")
            self.assertEqual(packet["type"], "bot-ready")
            self.assertEqual(packet["id"], "hi")
            self.assertEqual(packet["data"]["version"], expected)
            self.assertTrue(packet["data"]["capabilities"]["audio_out"])
        self.emit("bot-llm-text", text="hi")
        self.emit("bot-started-speaking")
        self.emit("turn_done")
        self.assertFalse(self.payloads("llm-raw-text"))
        self.assertTrue(self.payloads("bot-output")[0]["spoken"])

    def test_version_warning_is_nonfatal(self):
        for version in (None, [], "3.0.0", "2.bad"):
            self.client("client-ready", version=version)
            warning, response = self.packets[-2:]
            self.assertEqual(warning["type"], "error-response")
            self.assertEqual(response["type"], "bot-ready")
            self.assertEqual(response["id"], warning["id"])

    def test_turn_and_metrics(self):
        self.client("client-ready", version="2.5.0")
        self.emit("user-started-speaking")
        self.emit("user-transcription", text="hel", final=False)
        self.emit("user-stopped-speaking")
        self.emit("user-transcription", text="hello", final=True)
        self.emit("bot-llm-started")
        self.emit("bot-llm-text", text="Hi")
        self.emit("bot-llm-text", text=" 🎤")
        self.emit("bot-llm-stopped")
        self.emit("bot-started-speaking")
        self.emit("bot-stopped-speaking")
        self.rtvi.event({**STATS, "private": "sensitive"})
        self.emit("turn_done")
        self.assertTrue(all(packet["label"] == LABEL for packet in self.packets))
        for kind in ("user-transcription", "user-input", "stt-raw-text"):
            interim, final = self.payloads(kind)
            self.assertFalse(interim["final"])
            self.assertTrue(final["final"])
            self.assertIsNotNone(datetime.fromisoformat(final["timestamp"]).tzinfo)
        for kind in ("bot-llm-text", "llm-raw-text"):
            self.assertEqual([d["text"] for d in self.payloads(kind)], ["Hi", " 🎤"])
        (output,) = self.payloads("bot-output")
        self.assertEqual(output["text"], "Hi 🎤")
        self.assertEqual(output["spoken_status"], "completed")
        for kind in (
            "vad-user-started-speaking",
            "user-stopped-speaking",
            "bot-started-speaking",
            "bot-stopped-speaking",
        ):
            self.assertEqual(self.payloads(kind), [None])
        (metrics,) = self.payloads("metrics")
        self.assertEqual(metrics["ttfb"][0]["value"], 0.007)
        self.assertEqual(metrics["processing"][0]["value"], 0.245)
        self.assertEqual(
            self.payloads("server-message"), [STATS, {"type": "turn_done"}]
        )
        self.assertNotIn("sensitive", str(self.packets))

    def test_interrupt_coalesces_and_discards_unspoken_text(self):
        self.emit("bot-llm-started")
        self.emit("bot-llm-text", text="discard")
        self.emit("bot-started-speaking")
        for index in range(2):
            self.client("client-message", request_id=str(index), t="interrupt")
            packet = self.packets[-1]
            self.assertEqual(packet["type"], "server-response")
            self.assertEqual(packet["id"], str(index))
            self.assertEqual(packet["data"]["t"], "interrupt")
        self.assertEqual(self.rtvi.controls.get_nowait(), "interrupt")
        self.assertTrue(self.rtvi.controls.empty())
        self.emit("interrupted")
        self.assertEqual(self.payloads("bot-interrupted"), [None])
        self.assertEqual(self.payloads("bot-llm-stopped"), [None])
        self.assertEqual(self.payloads("bot-stopped-speaking"), [None])
        self.emit("bot-llm-text", text="keep")
        self.emit("bot-started-speaking")
        self.emit("turn_done")
        self.assertEqual([d["text"] for d in self.payloads("bot-output")], ["keep"])

    def test_malformed_and_unknown_controls(self):
        for raw in ("ping:1", "{}", "{", "[]", b"\xff", "?" * (MAX_WIRE_BYTES + 1)):
            self.channel.emit("message", raw)
        self.assertFalse(self.packets)
        self.channel.emit("message", json.dumps({"label": LABEL}))
        self.assertFalse(self.payloads("error")[0]["fatal"])
        self.client("client-message", t="unknown", d="sensitive")
        self.assertEqual(self.packets[-1]["type"], "error-response")
        self.assertNotIn("sensitive", str(self.packets))
        self.assertTrue(self.rtvi.controls.empty())

    def test_single_channel_and_cleanup(self):
        self.channel.emit(
            "message",
            json.dumps(
                {
                    "type": "signalling",
                    "message": {
                        "type": "trackStatus",
                        "receiver_index": 0,
                        "enabled": False,
                    },
                }
            ),
        )
        self.assertTrue(self.rtvi.muted)
        other = Channel()
        self.rtvi.attach(other)
        self.assertEqual(other.readyState, "closed")
        self.client("disconnect-bot")
        self.client("disconnect-bot")
        self.disconnect.assert_called_once_with()
        self.emit("bot-llm-text", text="private")
        self.assertFalse(self.packets)
        self.assertEqual(self.channel.readyState, "closed")

    def test_channel_replacement_does_not_replay_old_text(self):
        self.emit("bot-llm-text", text="previous")
        self.channel.close()
        self.emit("bot-llm-text", text="missed")
        other = Channel()
        self.rtvi.attach(other)
        self.client("disconnect-bot")
        self.disconnect.assert_not_called()
        self.emit("bot-started-speaking")
        self.emit("turn_done")
        self.assertNotIn("bot-output", [msg["type"] for msg in other.packets])

    def test_failed_turn_recovers_after_oversized_event(self):
        self.emit("user-transcription", text="x" * MAX_WIRE_BYTES, final=False)
        self.assertTrue(self.payloads("error"))
        self.emit("bot-llm-started")
        self.emit("bot-llm-text", text="sensitive")
        self.emit("error", message="Voice turn failed")
        self.assertEqual(self.payloads("bot-llm-stopped"), [None])
        self.emit("bot-started-speaking")
        self.emit("turn_done")
        self.assertFalse(self.payloads("bot-output"))
        self.assertTrue(self.payloads("server-message"))

    def test_stalled_reader(self):
        self.channel.bufferedAmount = MAX_BUFFERED
        self.emit("bot-llm-text", text="text")
        self.assertEqual(self.channel.readyState, "closed")
        self.assertFalse(self.packets)


class ChannelTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_sctp(self):
        client = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        server = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        self.addAsyncCleanup(server.close)
        self.addAsyncCleanup(client.close)
        stopped = asyncio.Event()
        rtvi = RTVI(disconnect=stopped.set)
        self.addCleanup(rtvi.close)
        server.on("datachannel", rtvi.attach)
        channel = client.createDataChannel("chat")
        packets = asyncio.Queue()
        channel.on("message", lambda packet: packets.put_nowait(json.loads(packet)))
        channel.on(
            "open", lambda: channel.send(request("client-ready", version=VERSION))
        )
        async with asyncio.timeout(10):
            await client.setLocalDescription(await client.createOffer())
            await server.setRemoteDescription(client.localDescription)
            await server.setLocalDescription(await server.createAnswer())
            await client.setRemoteDescription(server.localDescription)
            self.assertEqual((await packets.get())["type"], "bot-ready")
            rtvi.event({"type": "bot-llm-text", "text": "hello"})
            self.assertEqual((await packets.get())["type"], "llm-raw-text")
            self.assertEqual((await packets.get())["data"], {"text": "hello"})
            channel.send(request("client-message", t="interrupt"))
            self.assertEqual(await rtvi.controls.get(), "interrupt")
            self.assertEqual((await packets.get())["type"], "server-response")
            channel.send(request("disconnect-bot"))
            await stopped.wait()
