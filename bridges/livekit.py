"""Publish a Bloodstream reply in a dedicated LiveKit room with one remote caller."""

import asyncio
import os

from livekit import rtc

from .client import bridge, race


async def audio(track, source, backend):
    stream = rtc.AudioStream(track, sample_rate=16000, num_channels=1, capacity=50)

    async def inbound():
        async for event in stream:
            yield bytes(event.frame.data)

    async def play(pcm):
        await source.capture_frame(rtc.AudioFrame(pcm, 24000, 1, len(pcm) // 2))

    async def clear():
        source.clear_queue()

    try:
        await bridge(backend, inbound(), play, clear)
    finally:
        await stream.aclose()


async def run(args):
    url, token = os.environ["LIVEKIT_URL"], os.environ["LIVEKIT_TOKEN"]
    identity = os.getenv("LIVEKIT_PARTICIPANT_IDENTITY")
    room = rtc.Room()
    selected = asyncio.get_running_loop().create_future()
    closed = asyncio.Event()

    @room.on("track_subscribed")
    def subscribed(track, publication, participant):
        if (
            not selected.done()
            and track.kind == rtc.TrackKind.KIND_AUDIO
            and (not identity or identity == participant.identity)
        ):
            selected.set_result(track)

    @room.on("track_unsubscribed")
    def unsubscribed(track, publication, participant):
        if selected.done() and not selected.cancelled() and selected.result() == track:
            closed.set()

    @room.on("disconnected")
    def disconnected(*args):
        closed.set()

    async def listen():
        track = await selected
        await audio(track, source, args.backend)

    source = rtc.AudioSource(24000, 1, queue_size_ms=200)
    try:
        await room.connect(url, token)
        out = rtc.LocalAudioTrack.create_audio_track("bloodstream", source)
        opts = rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE)
        await room.local_participant.publish_track(out, opts)
        await race(listen(), closed.wait())
    finally:
        await room.disconnect()
        await source.aclose()
