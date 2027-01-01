# Browser, room and phone calls

[Bloodstream](../README.md) · [Raw WebSocket protocol](websocket.md) · [Bridge source](../bridges)

The optional Python bridges send mono PCM16 in 20 ms frames at 16 kHz to the native server and play its 24 kHz response. Bloodstream handles voice activity detection, interruptions and inference. WebRTC supports multiple peers. The room and phone adapters handle one call each.

## Browser playground

Run this from the repo root with Blood, a C toolchain and uv installed. The launcher builds a missing executable. After editing the native source, rebuild with `blood build --release`.

```sh
uv run --project bridges --locked --extra webrtc python -m bridges playground
```

To enable the Wasm features, run `sh wasm/build.sh` first or extract the [Wasm artifact](../wasm/) into `wasm/`. Refresh the page after a rebuild. The **Local speech** indicator uses a separate microphone branch. An AudioWorklet resamples 20 ms frames to 16 kHz and uses the Blood energy detector by default. Select **Silero for local speech detection** before starting a call to use the embedded neural model. The indicator does not control the server's turn detection. Without the module, WebRTC calls still work.

In mock mode, expand **Try a booking flow** to run the scripted agent in a separate Wasm instance. Enter `morning`, then `actually afternoon`, then `yes`. The demo accepts typed turns without a microphone or a WebRTC connection. **Start over** releases the previous session.

The launcher starts a private, token-protected `stream-mock --serve --vad` process on an ephemeral port. The page opens at <http://127.0.0.1:8090/>. Use `--no-open` to skip opening a tab or `--port 8091` to change the HTTP port. Use headphones, choose **Start call** and grant microphone permission. Speak for a moment and pause for half a second. The mock transcript and reply are scripted. The audio input, speech detection and playback are real.

**Mute** disables the local microphone track. **Interrupt** cancels pending work and clears the playback queue. Speaking over a reply also interrupts it. **Hang up** stops capture and closes the peer. Ctrl-C ends the bridge and native process. Browser echo cancellation, noise suppression and automatic gain are requested when you start the next call. Support depends on your device.

For live recognition, chat and synthesis, export the [selected providers’ keys](providers.md) and add `--live`. The launcher does not read `.env` automatically. Only source your own trusted file.

```sh
(set -a && source ./.env && uv run --project bridges --locked --extra webrtc python -m bridges playground --live)
```

Live mode uses `stream-openai` with the selected cascaded providers. Audio and transcripts can leave the machine and incur charges. For direct speech-to-speech use [`playground --realtime`](browser-realtime.md) or the [native macOS client](realtime.md). Use the playground on a trusted machine. Any local process can connect to the HTTP bridge. The backend bearer stays on the server. Browser signaling requires the same origin. No STUN or TURN relay is configured.

## SmallWebRTC signaling

The [bridge](../bridges/webrtc.py) accepts one microphone per peer, returns audio and negotiates reserved camera or screen-share tracks as inactive. A server handles at most 16 peers, including pending connections. Media travels over WebRTC. Control messages use an ordered `chat` data channel. The legacy `POST /offer` path still takes and returns raw SDP from the same browser origin.

| JSON request | Behavior |
| --- | --- |
| `POST /api/offer` with `type: "offer"` and `sdp` | Returns `type: "answer"`, `sdp` and a server-generated `pc_id` |
| POST with existing `pc_id` | Renegotiates the call. Add `restart_pc: true` for a fresh peer and session. A stale ID starts a new peer. |
| `PATCH /api/offer` with `pc_id` and `candidates` | Adds trickled ICE candidates with `candidate`, `sdp_mid` and `sdp_mline_index`. Browser camelCase keys are accepted. |
| `DELETE /api/offer` with `pc_id` | Closes the call and releases the backend session |

The [RTVI adapter](../bridges/rtvi.py) implements the 2.5.0 audio subset. It handles `client-ready` / `bot-ready`, speech boundaries, interim and final transcripts, model text, completed bot output, interruption, metrics and disconnect. Send a `client-message` with `data: {"t":"interrupt"}` to interrupt. Server messages carry turn timings in milliseconds, `interrupted` and `turn_done`. Timings describe native processing and pacing. They exclude network delay and browser playback. No video, screen sharing, tools or full RTVI configuration API is implemented.

See the [published JavaScript SDK example](../bridges/interop/client.js) and its [Chromium integration check](../bridges/interop/check.mjs). It uses the SDK's WavMediaManager to keep the test local. The standalone playground needs neither Node nor npm.

## Separate bridge and backend

Use this setup to connect your own client or reuse a running server. Start `./bloodstream stream-mock --serve --vad` in one terminal. In a second terminal at the same root run the following.

```sh
uv sync --project bridges --python 3.12 --locked --all-extras
py=bridges/.venv/bin/python
"$py" -m bridges webrtc
```

For a smaller installation, replace `--all-extras` with `--extra webrtc`, `--extra twilio` or `--extra livekit`. SIP and RTP need no extras. Use raw WebSocket audio without `--protobuf`. Set the same `BLOODSTREAM_TOKEN` in both terminals to enable backend authentication. Set `BLOODSTREAM_PORT` or pass `--backend ws://127.0.0.1:9876` **before** the bridge name. For the integrated playground the backend address is chosen automatically.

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
`"$py" -B -m unittest -v bridges.test_transports bridges.test_signaling bridges.test_rtvi bridges.test_playground`. Set `BLOODSTREAM_BIN` to
test a different executable. Tests use synthetic sound, paired WebRTC peers,
local LiveKit SDK tracks, signed Twilio fixtures and a loopback SIP/RTP
caller. They need local sockets and use no accounts, microphones or speakers.
A hosted LiveKit room, a carrier trunk and a real Twilio call each require
separate deployment checks.


For the browser and published SDK tests, install Chromium and the test-only npm dependencies first. The launcher test starts its own private mock server. Both clients use synthetic microphones.

```sh
npm ci --prefix bridges/interop --ignore-scripts
bridges/interop/node_modules/.bin/playwright install chromium --only-shell
uv run --project bridges --locked --extra webrtc --with playwright python -m playwright install chromium --only-shell
BLOODSTREAM_TEST_SDK=1 uv run --project bridges --locked --extra webrtc --with playwright python -B -m unittest -v bridges.test_playground bridges.test_browser
```
