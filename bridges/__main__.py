"""Local playground and transport bridges for Bloodstream."""

import argparse
import asyncio
import os
from importlib import import_module


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--backend", default="ws://127.0.0.1:" + os.getenv("BLOODSTREAM_PORT", "8765")
    )
    commands = parser.add_subparsers(dest="mode", required=True)
    for name, port in (
        ("playground", 8090),
        ("gateway", 8092),
        ("webrtc", 8090),
        ("twilio", 8091),
        ("sip", 5062),
        ("rtp", 4000),
    ):
        cmd = commands.add_parser(name)
        cmd.add_argument("--port", type=int, default=port)
        if name == "playground":
            provider = cmd.add_mutually_exclusive_group()
            provider.add_argument(
                "--realtime",
                action="store_true",
                help="Use direct OpenAI Realtime speech over WebRTC. Charges apply.",
            )
            provider.add_argument(
                "--live",
                action="store_true",
                help="Send microphone audio to configured providers. Charges may apply.",
            )
            cmd.add_argument(
                "--no-open",
                action="store_true",
                help="Print the URL without opening a browser.",
            )
        if name == "sip":
            cmd.add_argument("--rtp-port", type=int, default=4000)
            cmd.add_argument("--pbx-port", type=int, default=5060)
        if name == "rtp":
            cmd.add_argument("--peer-port", type=int, required=True)
    commands.add_parser("livekit")
    args = parser.parse_args()
    for key, value in vars(args).items():
        if key.endswith("port") and not 1 <= value <= 65535:
            parser.error(f"{key} must be 1..65535")
    module = "phone" if args.mode in ("sip", "rtp") else args.mode
    try:
        asyncio.run(import_module(f"bridges.{module}").run(args))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
