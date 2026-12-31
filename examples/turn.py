"""Send a mono 16 kHz PCM16 WAV to a running Bloodstream server."""
import argparse
import wave

from websockets.sync.client import connect

parser = argparse.ArgumentParser()
parser.add_argument("input")
parser.add_argument("output")
parser.add_argument("--echo", action="store_true", help="expect 16 kHz output")
parser.add_argument("--url", default="ws://127.0.0.1:8765")
args = parser.parse_args()

with wave.open(args.input, "rb") as source:
    if (source.getnchannels(), source.getsampwidth(), source.getframerate()) != (1, 2, 16000):
        parser.error("expected mono PCM16 at 16000 Hz")
    if not 0 < source.getnframes() <= 960000:
        parser.error("expected up to 60 seconds of audio")
    pcm = source.readframes(source.getnframes())

with connect(args.url, proxy=None, ping_interval=None) as ws:
    ws.send(pcm)
    ws.send("turn_end")
    reply = bytearray()
    while True:
        frame = ws.recv(timeout=200)
        if frame == "turn_done":
            break
        if isinstance(frame, str):
            raise SystemExit(frame)
        reply.extend(frame)
    ws.send("end")

with wave.open(args.output, "wb") as output:
    output.setparams((1, 2, 16000 if args.echo else 24000, 0, "NONE", ""))
    output.writeframes(reply)
