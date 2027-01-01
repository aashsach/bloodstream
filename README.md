<div align="center">

<img src="docs/assets/bloodstream.png" width="100%" alt="Bloodstream — red waveform and drop logo">

**Build real-time voice agents in [Blood](https://github.com/anomalyco/blood). Inspired by [Pipecat](https://github.com/pipecat-ai/pipecat).**

[Download](https://github.com/aashsach/bloodstream/releases/latest) · [Quick start](#quick-start) · [Wasm SDK](#wasm-sdk) · [Flows](#conversation-flows) · [Browser playground](#browser-playground) · [Talk to it](#continuous-conversation) · [Benchmarks](#benchmarks) · [Capabilities](#capabilities) · [Verification](#verification) · [WebSocket guide](docs/websocket.md) · [Contribute](CONTRIBUTING.md)

</div>

Speak, pause for a reply, then interrupt it mid-sentence. Bloodstream handles turn detection, streams speech and stops playback when you start talking again. Run it on your Mac or serve multiple conversations from one WebSocket process.

**Start offline.** The first demo runs in memory with scripted providers. No microphone, Python runtime, or API key required.

## Quick start

[Download the release](https://github.com/aashsach/bloodstream/releases/latest) for Apple silicon or Linux x86-64/ARM64. [Verify the checksum](docs/deploy.md#releases), extract the archive, enter its directory and run `./bloodstream demo`.

To build from source, use Blood 0.0.28 and a C toolchain. The first build downloads pinned AWS-LC libraries for TLS. Linux also needs libatomic. See [which features require other languages and libraries](docs/languages.md).

```sh
git clone https://github.com/aashsach/bloodstream.git
cd bloodstream
blood pkg fetch
blood build
./bloodstream demo
```

```text
user: Hello
assistant: Hello from Bloodstream
3840 bytes at 24000 Hz
```

Those 3,840 bytes are **80 ms of silence**. The mock synthesizer returns a known audio buffer, so you can check the entire path down to the last sample.

### Wasm SDK

Build an agent with [JavaScript or TypeScript](sdk/) and choose the callbacks that handle recognition, model requests, tools and synthesis. Wasm manages the conversation history, tool permissions, flow transitions and interruptions. The SDK includes RMS and Silero speech detection, resampling, microphone capture and playback.

From the repository root with Blood 0.0.28, `wasm-ld` and Node 24+, try these [offline examples](examples/wasm/).

```sh
sh wasm/build.sh
node examples/wasm/text.mjs       # Remember a user's first idea
node examples/wasm/pipeline.mjs   # Remove personal details before processing
node examples/wasm/flow.mjs       # Call tools to record, retry and approve an intro
node examples/wasm/interrupt.mjs  # Cancel a slow reply and start a new turn
node examples/wasm/serve.mjs      # Open the interactive recording booth
```

Visit [the recording booth](http://127.0.0.1:8080/examples/wasm/) after starting the server. Type a show title, record a take or type an intro, then retry or keep it. Audio stays on your device. The demo uses scripted replies. For real speech services, see the [voice assistant integration](examples/wasm/voice.ts) and [backend contracts](sdk/README.md#connect-live-speech-providers).

### Conversation flows

The [agent runtime](docs/runtime.md) serves chat and booking sessions in the same process. Start `./bloodstream stream-mock --serve` and connect to `/events` for chat or `/booking/events` for a booking. A slow model request can remain pending while another session gets its response.

Try a two-turn booking with [Flow Manager](docs/flows.md). The first turn picks a slot. The next turn can confirm or cancel it. The example keeps its own session state and never contacts a calendar.

```sh
./bloodstream flow-demo morning yes
# [confirm] Confirm the morning appointment?
# [booked] Morning appointment booked.

./bloodstream flow-demo afternoon no
# [confirm] Confirm the afternoon appointment?
# [cancelled] Booking cancelled.

./bloodstream flow-demo morning "actually afternoon" yes
# [confirm] Confirm the morning appointment?
# [confirm] Confirm the afternoon appointment?
# [booked] Afternoon appointment booked.
```

Use `flow-openai` for live text or `local-openai --booking` for a continuous microphone conversation on macOS. Both require an OpenAI key and can incur charges. The original `local-flow` demo records one short utterance at a time.

### Browser playground

With [uv](https://docs.astral.sh/uv/) installed, launch the local WebRTC server and open a browser in one command from the repo root.

```sh
uv run --project bridges --locked --extra webrtc python -m bridges playground
```

For local speech detection and an offline booking demo, run `sh wasm/build.sh` before launching or put the [prebuilt module](wasm/) at `wasm/bloodstream.wasm`. Open **Try a booking flow**, type `morning`, then `actually afternoon`, then `yes`. This demo runs in the browser without a call or calendar access.

Choose **Start call**, allow microphone access, speak and pause. The mock server detects speech and plays a short tone. Its transcript is scripted. Watch the waveforms and turn timings, mute the mic or interrupt playback. **Hang up** releases the microphone. Stop the server with Ctrl-C.

[![The local voice playground showing a scripted conversation and turn timings](docs/assets/playground.png)](docs/transports.md#browser-playground)

For direct [OpenAI speech-to-speech](docs/browser-realtime.md), export `OPENAI_API_KEY` in your terminal and run the command below. Enter the local access code printed in the terminal. Your browser sends microphone audio directly to OpenAI once you start a call.

```sh
uv run --project bridges --locked --extra webrtc python -m bridges playground --realtime
```

Use [`--live`](docs/transports.md#browser-playground) instead to combine recognition, chat and synthesis providers. Both live modes can incur charges.

### Hear it on your Mac

Run `./bloodstream local-audio-check` to test the Realtime audio path offline. It plays a short tone and reports microphone levels and playback completion. To hear your own voice, run the echo check below.

```sh
./bloodstream local-echo
```

Say something for three seconds. You'll hear your own voice back through the default speakers. Then try `./bloodstream local` to put the mock providers in the middle. You'll hear a short tone and see the scripted conversation in your terminal.

Both commands use macOS AudioToolbox and keep the recording in memory. Allow microphone access for your terminal when prompted. Each run captures one turn, plays the response, then exits.

## Continuous conversation

Wear headphones to keep the microphone from picking up the assistant. Try `./bloodstream local-mock` first. Say a few words and pause. Each detected turn triggers a short tone. Speak again to interrupt playback. Press **Ctrl-C** to stop.

For a live conversation, set `OPENAI_API_KEY` in a private `.env` file using the [template](.env.example). Run from the repository root in Bash or Zsh.

```sh
(set -a && source ./.env && ./bloodstream local-openai)
```

**Live mode sends microphone audio, transcripts and chat history to the configured provider and can incur charges.** Long utterances can start uploading while you speak. Set `BLOODSTREAM_MAX_TURNS=1` to exit after one completed reply. The executable reads the process environment, so an already configured shell can run `./bloodstream local-openai` directly.

| Setting | Default | When to change it |
| --- | --- | --- |
| `BLOODSTREAM_VAD_THRESHOLD` | 600 PCM16 RMS | Raise it for background noise or lower it for a quiet voice |
| `BLOODSTREAM_VAD_END_FRAMES` | 25 × 20 ms | Increase it if the assistant cuts in during pauses |
| `BLOODSTREAM_MAX_TURNS` | 0 | Limit the number of completed local turns, or leave at zero for continuous listening |

## Choose a voice stack

| Goal | How to run it |
| --- | --- |
| Route a multi-turn conversation | [Flow Manager, tool handlers and booking example](docs/flows.md) |
| OpenAI speech-to-speech in a browser | [`playground --realtime`](docs/browser-realtime.md) |
| OpenAI speech-to-speech on macOS | [`./bloodstream local-realtime`](docs/realtime.md) with macOS echo cancellation and optional semantic VAD |
| Persistent transcription on macOS | [`./bloodstream local-transcribe`](docs/realtime.md#transcription) |
| Mix speech providers | [Select Deepgram or OpenAI recognition and Cartesia, ElevenLabs or OpenAI synthesis](docs/providers.md). OpenAI handles chat. |
| Host several calls | [`./bloodstream stream-mock --serve --vad`](docs/websocket.md#concurrent-sessions) or use `stream-openai` with the selected providers |
| Connect a browser, room or phone | [WebRTC, LiveKit, Twilio and SIP/RTP bridges](docs/transports.md) |
| Native voice detection | Use [built-in Silero](docs/native-vad.md) with `./bloodstream local-mock --silero` on macOS |
| Filter room audio | [Silero microphone client with echo cancellation and noise suppression](docs/dsp.md) |

The native server runs without Python. The bridges, Silero client and [OpenTelemetry exporter](docs/telemetry.md) are optional Python tools. See [deployment](docs/deploy.md) for containers, access controls and release builds.

## Inside a turn

![A voice turn takes 16 kHz PCM through speech recognition, conversation history and synthesis to 24 kHz playback.](docs/assets/turn.svg)

[voicecore](core/package.blood) is the reusable Blood package for frame types, audio, mock services and pipelines. The [worker guide](docs/pipeline.md) shows how to run stages concurrently with bounded queues and fan out across parallel branches.

The [basic pipeline](core/pipeline/pipeline.blood) fits on one line.

```blood
pub fn voice() -> Pipeline { Pipeline { stages: [.STT, .LLM, .TTS] } }
```

| Stage | Input | Output |
| --- | --- | --- |
| Speech recognition | Mono PCM16 audio | A transcript for the user turn |
| Language model | Transcript and session history | Assistant reply as text |
| Speech synthesis | Assistant reply | Mono PCM16 audio for playback |

The [streaming session](app/streaming/session.blood) runs capture, chat and synthesis concurrently. It sends completed audio segments for transcription, reads text deltas, and starts synthesizing the first phrase while chat continues generating. Voice activity detection (VAD) uses 60 ms of onset and up to 200 ms of pre-roll.

When speech resumes, the [local loop](app/streaming/microphone.blood) stops queued playback and cancels outstanding requests. Only completed exchanges enter the next prompt. Chat retains the last 12 pairs. [Flows](docs/flows.md) have a configurable budget that keeps tool calls with their results. A canceled request may already have consumed provider tokens.

Three transports share the same frame types. [Memory](core/memory/memory.blood) uses a bounded queue, [local audio](app/transports/local/audio.blood) captures 20 ms buffers, and [WebSocket](app/transports/websocket/session.blood) paces output in chunks of up to 40 ms.

<details>
<summary><strong>Build a provider or processor</strong></summary>

Implement one of the [service interfaces](core/contracts.blood) as a Blood layer. The [mock providers](core/mock/mock.blood) are the smallest examples. Bind your layer in the `provide` block in [main.blood](app/main.blood) and keep the other two services mocked. Return `services.Failure` with a message safe to show the client.

Use [`processors.Stage.Map`](core/processors/processor.blood) for a frame transform. A pipeline starts with `Start`, routes downstream frames in stage order and upstream frames in reverse, then closes on `End` or `Cancel`. For a finite batch, `memory.run` handles backpressure. If you manage the queue yourself, `offer` returns false when full or closed. Drain before retrying a full queue.

</details>

## Capabilities

Choose a pipeline with separate recognition, chat and synthesis stages, or connect directly to OpenAI Realtime for speech-to-speech.

| Area | Working today | Current boundary |
| --- | --- | --- |
| Pipeline | Ordered frames, reverse routing, bounded queues, interruption, history rollback | One active reply per conversation |
| [Agent runtime](docs/runtime.md) | Per-session deadlines, deferred tools, stale result rejection and graceful drain | WebSocket routes offer chat and a booking example. Custom graphs use the Blood API. |
| Local audio | Continuous microphone and speaker queues on macOS, energy VAD and barge-in | Native modes use default devices. The optional DSP client provides echo cancellation. |
| WebRTC | Browser audio, SmallWebRTC signaling and RTVI voice events | Local Python bridge, up to 16 audio peers, host ICE only |
| WebSocket | Raw PCM or Protobuf, explicit or automatic turns, streaming audio | Multi-session serving requires a streaming mode and `--serve` |
| Protobuf | Audio, text, transcription, message and interruption frames | Turn controls use plain text |
| Providers | OpenAI Realtime, OpenAI HTTP, Deepgram, ElevenLabs, Cartesia and mocks | Cascaded recognition transcribes segments. Direct Realtime modes use persistent sockets. |
| Audio | Mono PCM16 resampling between 8 and 48 kHz | Raw input expects 16 kHz, voice playback uses 24 kHz |

Long speech is divided at a quiet 20 ms interval near the four-second mark when at least five seconds are buffered. Each segment is transcribed independently, so words spanning a split can be misheard. The optional telephony bridges handle one call each.

### Send a WAV through the server

Start `./bloodstream echo` in one terminal. In another, send a mono 16 kHz PCM16 WAV up to 60 seconds long.

```sh
uv run --no-project --with 'websockets>=15' python examples/turn.py input.wav echo.wav --echo
```

For a synthesized reply, switch to `./bloodstream stream-mock` or `./bloodstream stream-openai` and omit `--echo`. OpenAI mode sends audio and conversation data to the configured provider and can incur charges. See the [WebSocket guide](docs/websocket.md) for credentials, models, commands and wire format.

## Benchmarks

One Bloodstream process served **1,000 concurrent WebSocket sessions** in the [v0.4 load test](docs/load.md). All 5,000 turns in that group delivered the full 240 ms reply. The driver opened up to 32 connections at a time. In a separate [interruption check](docs/load.md#interruptions), the server acknowledged 99% of interruptions within 0.09 ms.

| Connected clients | First audio p50 / p99 | Server CPU ms / turn | Peak sampled RSS |
| ---: | ---: | ---: | ---: |
| 10 | 0.53 / 1.08 ms | 0.480 | 5.77 MiB |
| 100 | 2.24 / 4.02 ms | 0.236 | 10.45 MiB |
| 500 | 3.02 / 9.25 ms | 0.109 | 31.28 MiB |
| 1,000 | 3.70 / 17.07 ms | 0.085 | 57.22 MiB |

The [three-engine comparison](docs/benchmarks.md#v04-three-engine-results) covers 900 timed turns with one process per session. With four streaming sessions, median first audio was **0.289 ms for Bloodstream**, 0.350 ms for Flowcat and 1.431 ms for Pipecat. Bloodstream used 0.663 ms of CPU per turn and 22.94 MiB combined RSS. Bloodstream and Flowcat's trial medians overlapped. Both workloads use local mock providers and exclude model inference and physical audio.

## Verification

Run `blood test` for the native suite. The [loopback suite](examples/check_loopback.py) checks the compiled executable against a Python WebSocket client and reference Protobuf bindings.

| Check | What passed |
| --- | --- |
| [Pipeline](core/pipeline/pipeline_tests.blood) | Frame order in both directions, a capacity-one queue, cancellation, graceful drain and rollback |
| [Agent runtime](examples/check_runtime.py) | Concurrent chat and booking, model timeout, rollback, cancellation and a fresh booking after interruption |
| [Readiness](examples/check_readiness.py) | Buffered input, partial frames, idle handshakes, tool wakeups and independent playback timers |
| [Audio](core/audio/audio_tests.blood) and [devices](app/transports/local/audio_tests.blood) | WAV headers, partial chunks, timestamps, simulated microphone and speaker failures |
| [Wire format](app/serializers/protobuf_tests.blood) | Explicit zero timestamps, empty interruption frames and malformed input |
| [Native loopback](examples/check_loopback.py) | Byte-identical WAV echo, Python Protobuf round trips, paced output and listener teardown |
| [OpenAI adapters](app/services/openai/provider.blood) | Recovery from a simulated HTTP 429 followed by two turns with shared history |

The [streaming checks](examples/check_streaming.py) keep the chat response open until the client receives PCM, verify cancellation of a stalled transcription, and check turn history after a retry. They run offline with simulated services. The [microphone tests](app/streaming/session_tests.blood) use a simulated device.

Separate smoke checks completed a three-second macOS hardware echo and an OpenAI streaming turn using synthetic speech. The live client received its first PCM after **3.79 s** and the full 1.2-second reply after **5.04 s**. This is one observation, measured from `turn_end`. A separate live Realtime check sent one synthetic utterance and received 31,200 bytes of audio. A local Mac speaker check played a quiet synthetic phrase with voice processing enabled. None of the captured frames during playback reached the energy detector’s default threshold. These checks do not measure conversation quality across rooms or devices.

```sh
blood check
BLOOD_NO_VERDICT_CACHE=1 blood test
blood lint
blood build
uv run --no-project --with 'websockets>=15' python -B examples/check_streaming.py
uv run --no-project --with 'websockets>=15' python -B examples/check_sessions.py
uv run --no-project --with 'websockets>=15' python -B examples/check_providers.py
uv run --no-project --with 'websockets>=15' python -B examples/check_realtime.py
python3 -B examples/check_flows.py
uv run --no-project --with websockets==15.0.1 python -B examples/check_runtime.py
```

See the [interoperability guide](docs/websocket.md#interoperability-checks) to run the Protobuf checks.

## Contributing

Found a dropped frame, delayed reply or unexpected interruption? [Report a reproducible case](https://github.com/aashsach/bloodstream/issues/new/choose) or [add a regression test](CONTRIBUTING.md). Use synthetic audio for shared examples.

---

Bloodstream is released under the [MIT License](LICENSE). Adapted upstream material, including the Protobuf wire schema, retains its [BSD 2-Clause notice](THIRD_PARTY_NOTICES).
