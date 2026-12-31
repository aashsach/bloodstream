"""Pipecat reference server for the Bloodstream raw WebSocket fixture protocol."""

import asyncio
import socket
import struct
import sys

from loguru import logger

logger.remove()
logger.add(sys.stderr, level="WARNING")

from pipecat.frames.frames import (
    InputAudioRawFrame,
    OutputAudioRawFrame,
    OutputTransportMessageFrame,
    TextFrame,
    TranscriptionFrame,
)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.serializers.base_serializer import FrameSerializer
from pipecat.transports.websocket.server import (
    SingleClientWebsocketServerParams,
    SingleClientWebsocketServerTransport,
)
from pipecat.workers.runner import WorkerRunner


class RawFrames(FrameSerializer):
    """Buffer raw PCM until the same boundary used by Bloodstream's mock server."""

    def __init__(self, echo, streaming):
        super().__init__()
        self.echo = echo
        self.streaming = streaming
        self.next_send = None
        self.pcm = bytearray()

    async def deserialize(self, data):
        if isinstance(data, bytes):
            if self.echo:
                return [InputAudioRawFrame(data, 16000, 1)]
            self.pcm.extend(data)
        elif data == "interrupt":
            self.pcm.clear()
        elif data == "turn_end":
            if not self.pcm:
                return [OutputTransportMessageFrame("error: empty turn")]
            frame = InputAudioRawFrame(bytes(self.pcm), 16000, 1)
            self.pcm.clear()
            return [frame]
        else:
            raise ValueError("unexpected benchmark control")
        return []

    async def serialize(self, frame):
        if isinstance(frame, OutputAudioRawFrame):
            if self.streaming:
                # Match the other adapters' sample clock, including the last
                # packet's duration before turn_done. No extra transport sleep.
                loop = asyncio.get_running_loop()
                if self.next_send is None:
                    self.next_send = loop.time()
                else:
                    await asyncio.sleep(max(0, self.next_send - loop.time()))
                self.next_send += len(frame.audio) / 48000
            return [frame.audio]
        if isinstance(frame, OutputTransportMessageFrame):
            if self.streaming and self.next_send is not None:
                await asyncio.sleep(max(0, self.next_send - asyncio.get_running_loop().time()))
                self.next_send = None
            return [frame.message]
        return []


class Transform(FrameProcessor):
    """Forward framework controls and transform only the selected downstream type."""

    def __init__(self, source, convert):
        super().__init__()
        self.source = source
        self.convert = convert

    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        if direction == FrameDirection.DOWNSTREAM and isinstance(frame, self.source):
            for result in self.convert(frame):
                await self.push_frame(result, direction)
        else:
            await self.push_frame(frame, direction)


def mock_processors(streaming):
    history = []
    reply = "Hello from Bloodstream"
    fixture = bytes(3840)

    def synthesize(_):
        data = fixture
        if streaming:
            # Match the server's 500 Hz triangle at 24 kHz for 240 ms.
            phase = [(i + 12) % 48 for i in range(48)]
            period = struct.pack("<48h", *((min(p, 48 - p) - 12) * 128 for p in phase))
            data = period * 120
        return [
            OutputAudioRawFrame(data, 24000, 1),
            OutputTransportMessageFrame("turn_done"),
        ]

    def chat(transcript):
        history.extend([("user", transcript.text), ("assistant", reply)])
        return [TextFrame(reply)]

    return [
        Transform(InputAudioRawFrame, lambda _: [TranscriptionFrame("Hello", "user", "")]),
        Transform(TranscriptionFrame, chat),
        Transform(TextFrame, synthesize),
    ]


async def serve(mode):
    echo = mode == "echo"
    streaming = mode == "stream-mock"
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    transport = SingleClientWebsocketServerTransport(
        host="127.0.0.1",
        port=port,
        params=SingleClientWebsocketServerParams(
            serializer=RawFrames(echo, streaming),
            audio_in_enabled=True,
            audio_out_enabled=True,
            audio_out_10ms_chunks=2 if streaming else 4,
            audio_out_skip_pacing=streaming,
            audio_out_end_silence_secs=0,
            audio_out_auto_silence=False,
        ),
    )
    processors = (
        [Transform(InputAudioRawFrame, lambda f: [OutputAudioRawFrame(f.audio, 16000, 1)])]
        if echo
        else mock_processors(streaming)
    )
    worker = PipelineWorker(
        Pipeline([transport.input(), *processors, transport.output()]),
        cancel_on_idle_timeout=False,
        enable_rtvi=False,
        params=PipelineParams(
            audio_in_sample_rate=16000, audio_out_sample_rate=16000 if echo else 24000
        ),
    )

    @transport.event_handler("on_websocket_ready")
    async def ready(_):
        print(f"Listening on ws://127.0.0.1:{port}", flush=True)

    @transport.event_handler("on_client_disconnected")
    async def finish(_, websocket):
        await worker.stop_when_done()

    runner = WorkerRunner()
    await runner.add_workers(worker)
    await runner.run()


if __name__ == "__main__":
    asyncio.run(serve(sys.argv[1]))
