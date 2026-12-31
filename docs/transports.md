# Browser, room and phone calls

[Bloodstream](../README.md) · [Raw WebSocket protocol](websocket.md) · [Bridge source](../bridges)

Each optional Python bridge handles one call. It connects to Bloodstream over
loopback, sends mono PCM16 in 20 ms frames at 16 kHz and plays the paced 24 kHz
reply. Bloodstream owns speech detection, interruption and inference. The bridges
use raw streaming mode with `--vad`. Leave protobuf wrapping off.

## Start a local call

From the repo root, build and start the mock backend in one terminal.

```sh
blood build --release
./bloodstream stream-mock --vad
```

In a second terminal at the same root, install the optional adapters outside
the Blood package and start the browser bridge.

```sh
export UV_PROJECT_ENVIRONMENT="$(mktemp -d)/venv"
uv sync --project bridges --python 3.12 --locked --all-extras
py="$UV_PROJECT_ENVIRONMENT/bin/python"
"$py" -m bridges webrtc
```

Open <http://127.0.0.1:8090/>, use headphones, choose **Start**, allow the
microphone and say something. Pause for half a second to hear a short mock
tone. **Hang up** releases the microphone. [aiortc](https://aiortc.readthedocs.io/en/latest/api.html)
uses one audio track in each direction. Signaling checks the exact local
origin. ICE uses host candidates without a STUN or TURN service. Keep this
demo on a trusted machine.

Replace `--all-extras` with `--extra webrtc`, `--extra twilio` or
`--extra livekit` for a smaller installation. SIP and RTP need no extras.
Run a fresh bridge for each call. Restart the single-use backend after
disconnect or run the backend with `--serve`.

The bridge reads exported environment variables. Set the same
`BLOODSTREAM_TOKEN` in both terminals to enable bearer authentication.
Change the port via `BLOODSTREAM_PORT` or pass
`--backend ws://127.0.0.1:9876` **before** the bridge name. Keep the backend
private. Live providers and external calling services can transmit audio
off-device and incur charges.

## LiveKit room or SIP trunk

Set `LIVEKIT_URL` to your project WebSocket URL and `LIVEKIT_TOKEN` to a
short-lived participant JWT with join, subscribe and publish permissions for
one dedicated room. Optionally set `LIVEKIT_PARTICIPANT_IDENTITY` to the
caller's identity. Run `"$py" -m bridges livekit`. The bridge subscribes to the
first matching audio track, publishes the reply to the room, and exits on
track removal or disconnect. Everyone subscribed to the output can hear it.
See [LiveKit audio tracks](https://docs.livekit.io/transport/media/raw-tracks/).

For a public number, use [LiveKit inbound SIP](https://docs.livekit.io/telephony/accepting-calls/).
Configure your carrier's origination destination to the project's SIP URI.
Create an inbound trunk restricted to your E.164 number and the carrier's
signaling addresses or credentials. Associate that trunk with an individual
dispatch rule that creates one room per call. Have your application start a
bridge using a token for the room created by that dispatch. LiveKit terminates
the trunk and publishes the SIP caller as a room participant.

## Twilio bidirectional Media Streams

Terminate TLS on a trusted reverse proxy. Route WebSocket upgrades at
`/media` to `ws://127.0.0.1:8091/media`, preserving `X-Twilio-Signature`.
Export the account's `TWILIO_AUTH_TOKEN` securely and configure the exact
external HTTPS upgrade URL including its path, without query parameters.

```sh
export TWILIO_CALLBACK_URL=https://voice.example.test/media
"$py" -m bridges twilio
```

Replace the example host in both the environment and your number's TwiML.

```xml
<Response><Connect><Stream url="wss://voice.example.test/media" /></Connect></Response>
```

The bridge [validates the request signature](https://www.twilio.com/docs/usage/security)
before accepting a stream. It exchanges headerless mono 8 kHz μ-law audio and
sends [clear](https://www.twilio.com/docs/voice/media-streams/websocket-messages)
on interruption. Keep request signatures, tokens and call payloads out of logs.

## Trusted local PBX

Choose one of these two modes. Bind the PBX and media sockets to `127.0.0.1`.
Both use [RTP payload type 0](https://www.rfc-editor.org/rfc/rfc3551)
(PCMU at 8 kHz, one 160-byte packet every 20 ms). Late and duplicate packets
are discarded. During gaps the bridge feeds silence to VAD. Media inactivity
ends the relay after 60 seconds. Already transmitted packets cannot be recalled.

```sh
"$py" -m bridges sip --port 5062 --pbx-port 5060 --rtp-port 4000
```

Send a [SIP](https://www.rfc-editor.org/rfc/rfc3261) UDP INVITE from local
port 5060 to `sip:bloodstream@127.0.0.1:5062` with a single sendrecv
`application/sdp` offer. Disable direct media on the PBX. Include
`c=IN IP4 127.0.0.1` and, for example, `m=audio 4002 RTP/AVP 0`. Use the
same port for RTP transmission and reception. The bridge answers with its
local port 4000, starts media after ACK and accepts BYE. This small inbound
subset also handles OPTIONS and INVITE retransmission. It has no registrar,
authentication, outbound dialing, renegotiation, SRTP or public listener.
Terminate public calls on your PBX or LiveKit.

```sh
"$py" -m bridges rtp --port 4000 --peer-port 4002
```

For a gateway that already handles signaling, send media to port 4000 and
replace 4002 with the gateway's actual local RTP port. For example, configure
[Asterisk External Media](https://docs.asterisk.org/Development/Reference-Information/Asterisk-Framework-and-API-Examples/External-Media-and-ARI/)
with `external_host=127.0.0.1:4000`, `format=ulaw`, UDP and RTP, then use
the channel's `UNICASTRTP_LOCAL_PORT` for `--peer-port`.

## Verify offline

With the binary built and all extras installed, run
`"$py" -B -m unittest -v bridges.test_transports`. Set `BLOODSTREAM_BIN` to
test a different executable. Tests use synthetic sound, paired WebRTC peers,
local LiveKit SDK tracks, signed Twilio fixtures and a loopback SIP/RTP
caller. They need local sockets and use no accounts, microphones or speakers.
A hosted LiveKit room, a carrier trunk and a real Twilio call each require
separate deployment checks.
