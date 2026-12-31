"""Per-peer RTVI voice events and controls over a SmallWebRTC data channel.

This is the audio subset of the RTVI 2.5.0 wire protocol. Speech is carried
by WebRTC tracks. Clients can subscribe to model text as it is generated or
use bot-output for a completed spoken turn. No transcript is replayed when
a channel closes or another client joins.
"""

import asyncio
import json
import re
from datetime import UTC, datetime

from aiortc.exceptions import InvalidStateError

VERSION = "2.5.0"
CURRENT_VERSION = tuple(map(int, VERSION.split(".")))
LABEL = "rtvi-ai"
MAX_WIRE_BYTES = 60 * 1024
MAX_BUFFERED = 256 * 1024
METRICS = (
    "turn",
    "stt_ms",
    "first_token_ms",
    "first_audio_ms",
    "total_ms",
    "pcm_bytes",
    "interrupted",
)


class RTVI:
    """One synchronous event sink and bounded control queue per voice call."""

    def __init__(self, disconnect=None):
        self.controls = asyncio.Queue(maxsize=1)
        self.muted = False
        self._disconnect = disconnect
        self._channel = None
        self._closed = False
        self._version = CURRENT_VERSION
        self._segment = 0
        self._reset_turn()

    def _reset_turn(self):
        self._text = []
        self._text_size = 0
        self._heard = False
        self._generating = False
        self._speaking = False

    def attach(self, channel):
        """Attach the browser's channel once. SmallWebRTC uses a 'chat' label."""
        if self._closed or self._channel is not None:
            channel.close()
            return
        self._channel = channel

        @channel.on("message")
        def message(raw):
            if self._channel is channel:
                self._receive(raw)

        @channel.on("close")
        def closed():
            if self._channel is channel:
                self._channel = None
                self._reset_turn()
                self._version = CURRENT_VERSION

    def close(self):
        self._closed = True
        self._reset_turn()
        channel, self._channel = self._channel, None
        if channel is not None:
            channel.close()

    def _send(self, kind, data=None, request_id=None):
        channel = self._channel
        if channel is None or channel.readyState != "open":
            return
        packet = {"label": LABEL, "type": kind}
        if request_id is not None:
            packet["id"] = request_id
        if data is not None:
            packet["data"] = data
        wire = json.dumps(packet, ensure_ascii=False, separators=(",", ":"))
        size = len(wire.encode("utf-8"))
        # Do not let a stalled reader queue arbitrary amounts of transcript text.
        if size > MAX_WIRE_BYTES:
            self._error("Event exceeds channel message limit")
            return
        if channel.bufferedAmount + size > MAX_BUFFERED:
            self.close()
            return
        try:
            channel.send(wire)
        except InvalidStateError:
            self.close()

    def _error(self, message, request_id=None):
        if request_id is None:
            self._send("error", {"error": message, "fatal": False})
        else:
            self._send("error-response", {"error": message}, request_id)

    def _receive(self, raw):
        if not isinstance(raw, str | bytes) or len(raw) > MAX_WIRE_BYTES:
            return
        try:
            packet = json.loads(raw)
        except (ValueError, RecursionError):
            return
        if not isinstance(packet, dict):
            return
        if packet.get("type") == "signalling":
            status = packet.get("message")
            if (
                isinstance(status, dict)
                and status.get("type") == "trackStatus"
                and status.get("receiver_index") == 0
                and isinstance(status.get("enabled"), bool)
            ):
                self.muted = not status["enabled"]
            return
        if packet.get("label") != LABEL:
            return
        request_id = packet.get("id")
        if (
            not isinstance(request_id, str)
            or len(request_id) > 256
            or not request_id.isprintable()
        ):
            self._error("Expected a string request id")
            return
        data = packet.get("data")
        if not isinstance(data, dict):
            data = {}
        kind = packet.get("type")
        if kind == "client-ready":
            self._ready(request_id, data.get("version"))
        elif kind == "disconnect-bot":
            self.close()
            if self._disconnect:
                self._disconnect()
        elif kind == "client-message" and data.get("t") == "interrupt":
            # Coalesce duplicate requests while one is waiting for the upstream.
            if self.controls.empty():
                self.controls.put_nowait("interrupt")
            self._send(
                "server-response",
                {"t": "interrupt", "d": {"accepted": True}},
                request_id,
            )
        else:
            self._error("Unsupported request or invalid message data", request_id)

    def _ready(self, request_id, version):
        if isinstance(version, str) and re.fullmatch(
            r"[12]\.\d{1,6}\.\d{1,6}", version
        ):
            self._version = tuple(map(int, version.split(".")))
        else:
            # A version mismatch warns the client but still starts the session.
            self._error("Expected RTVI version 1.x.y or 2.x.y", request_id)
            self._version = CURRENT_VERSION
        self._send(
            "bot-ready",
            {
                "version": version if self._version[0] == 1 else VERSION,
                "about": {"library": "bloodstream"},
                "capabilities": {
                    "audio_in": True,
                    "audio_out": True,
                    "video_in": False,
                    "video_out": False,
                    "screen_in": False,
                    "metrics": True,
                },
            },
            request_id,
        )

    def _metrics(self, event):
        if not all(
            type(event.get(key)) is int and 0 <= event[key] < 2**64 for key in METRICS
        ):
            return
        # Blood's timings are cumulative from submission, not per-provider spans.
        self._send(
            "metrics",
            {
                "ttfb": [
                    {
                        "processor": "Bloodstream",
                        "value": event["first_audio_ms"] / 1000,
                    }
                ],
                "processing": [
                    {"processor": "Bloodstream", "value": event["total_ms"] / 1000}
                ],
            },
        )
        self._send(
            "server-message", {"type": "metrics", **{k: event[k] for k in METRICS}}
        )

    def _finish(self, kind):
        if self._generating:
            self._send("bot-llm-stopped")
        if self._speaking:
            self._send("bot-stopped-speaking")
            self._send("bot-tts-stopped")
        if kind == "interrupted":
            self._send("bot-interrupted")
        elif kind == "turn_done" and self._heard and self._text:
            self._segment += 1
            output = {
                "text": "".join(self._text),
                "output_type": "sentence",
                "segment_id": self._segment,
            }
            if self._version[0] == 1:
                output.update(
                    spoken=True, aggregated_by="sentence", text_type="sentence"
                )
            else:
                output.update(will_be_spoken=True, spoken_status="completed")
            self._send("bot-output", output)
        self._reset_turn()

    def event(self, event):
        """Translate a validated stream event. Never forward arbitrary backend fields."""
        if self._channel is None or self._channel.readyState != "open":
            return
        kind = event.get("type")
        if kind in ("user-started-speaking", "user-stopped-speaking"):
            self._send(f"vad-{kind}")
            self._send(kind)
        elif kind == "user-transcription":
            data = {
                "text": event["text"],
                "final": event["final"],
                "user_id": "user",
                "timestamp": datetime.now(UTC).isoformat(timespec="milliseconds"),
            }
            self._send("user-input", {**data, "input_type": "transcription"})
            if self._version >= (2, 2, 0):
                self._send("stt-raw-text", data)
            self._send(kind, data)
        elif kind == "bot-llm-started":
            self._generating = True
            self._send(kind)
        elif kind == "bot-llm-text":
            text = event["text"]
            if self._text is not None:
                # Skip the optional full-turn copy if it cannot fit in one message.
                self._text_size += len(text.encode("utf-8"))
                if self._text_size > MAX_WIRE_BYTES - 1024:
                    self._text = None
                elif text:
                    self._text.append(text)
            if self._version >= (2, 2, 0):
                self._send("llm-raw-text", {"text": text})
            self._send(kind, {"text": text})
        elif kind == "bot-llm-stopped":
            self._generating = False
            self._send(kind)
        elif kind == "bot-started-speaking":
            self._heard = self._speaking = True
            self._send("bot-tts-started")
            self._send(kind)
        elif kind == "bot-stopped-speaking" and self._speaking:
            self._speaking = False
            self._send(kind)
            self._send("bot-tts-stopped")
        elif kind in ("interrupted", "turn_done"):
            self._finish(kind)
            self._send("server-message", {"type": kind})
        elif kind == "metrics":
            self._metrics(event)
        elif kind == "error":
            self._finish(kind)
            self._error(event["message"])
