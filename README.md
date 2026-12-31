<div align="center">

<img src="docs/assets/bloodstream.png" width="100%" alt="Bloodstream — red waveform and drop logo">

**Build real-time voice agents in [Blood](https://github.com/anomalyco/blood). Inspired by [Pipecat](https://github.com/pipecat-ai/pipecat).**

[Download](https://github.com/aashsach/bloodstream/releases/latest) · [Quick start](#quick-start) · [Flows](#conversation-flows) · [Browser playground](#browser-playground) · [Talk to it](#continuous-conversation) · [Benchmarks](#benchmarks) · [Capabilities](#capabilities) · [Verification](#verification) · [WebSocket guide](docs/websocket.md) · [Contribute](CONTRIBUTING.md)

</div>

Speak, pause for a reply, then interrupt it mid-sentence. Bloodstream handles turn detection, streams speech and stops playback when you start talking again. Run it on your Mac or serve multiple conversations from one WebSocket process.

**Start offline.** The first demo runs in memory with scripted providers. No microphone, Python runtime, or API key required.

## Quick start

[Download the release](https://github.com/aashsach/bloodstream/releases/latest) for Apple silicon or Linux x86-64/ARM64. [Verify the checksum](docs/deploy.md#releases), extract the archive, enter its directory and run `./bloodstream demo`. The binary requires libcurl.

To build from source, use Blood 0.0.28, a C toolchain and libcurl development headers. The first dependency fetch requires network access.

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

### Conversation flows

Try a two-turn booking with [Flow Manager](docs/flows.md). The first turn picks a slot. The next turn can confirm or cancel it. The example keeps its own session state and never contacts a calendar.

```sh
./bloodstream flow-demo morning yes
# [confirm] Confirm the morning appointment?
# [booked] Morning appointment booked.

./bloodstream flow-demo afternoon no
# [confirm] Confirm the afternoon appointment?
# [cancelled] Booking cancelled.
```

Use `flow-openai` for live text or `local-flow` for a microphone conversation on macOS. Both require an OpenAI key and can incur charges.

### Browser playground

With [uv](https://docs.astral.sh/uv/) installed, launch the local WebRTC server and open a browser in one command from the repo root.

```sh
uv run --project bridges --locked --extra webrtc python -m bridges playground
```

Choose **Start call**, allow microphone access, speak and pause. The mock server detects speech and plays a short tone. Its transcript is scripted. Watch the waveforms and turn timings, mute the mic or interrupt playback. **Hang up** releases the microphone. Stop the server with Ctrl-C.

[![The local voice playground showing a scripted conversation and turn timings](docs/assets/playground.png)](docs/transports.md#browser-playground)

For direct [OpenAI speech-to-speech](docs/browser-realtime.md), export `OPENAI_API_KEY` in your terminal and run the command below. Enter the local access code printed in the terminal. Your browser sends microphone audio directly to OpenAI once you start a call.

```sh
uv run --project bridges --locked --extra webrtc python -m bridges playground --realtime
```

Use [`--live`](docs/transports.md#browser-playground) instead to combine recognition, chat and synthesis providers. Both live modes can incur charges.

### Hear it on your Mac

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
| Native voice detection | [Install Silero](docs/native-vad.md) and use `./bloodstream local-mock --silero` on macOS |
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

When speech resumes, the [local loop](app/streaming/microphone.blood) stops queued playback and cancels outstanding requests. Only completed exchanges enter the next prompt. The session retains the last 12 pairs. A canceled request may already have consumed provider tokens.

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

One Bloodstream process served **500 concurrent WebSocket sessions** in a local [streaming load test](docs/load.md). The latency test opened up to 32 connections at a time. In a separate [burst test](docs/load.md#connection-bursts), all 20 batches of 500 simultaneous opens completed without a reset or retry.

| Connected clients | Median time to first audio | p99 |
| ---: | ---: | ---: |
| 10 | 13.25 ms | 13.91 ms |
| 100 | 14.17 ms | 16.77 ms |
| 500 | 20.48 ms | 28.65 ms |

A separate two-minute soak completed 5,000 turns. Both tests used mock providers and excluded model inference and physical audio. See the [three-engine comparison](docs/benchmarks.md#phase-8-three-engines) for 450 timed turns and protocol checks.

## Verification

Run `blood test` for the native suite. The [loopback suite](examples/check_loopback.py) checks the compiled executable against a Python WebSocket client and reference Protobuf bindings.

| Check | What passed |
| --- | --- |
| [Pipeline](core/pipeline/pipeline_tests.blood) | Frame order in both directions, a capacity-one queue, cancellation, graceful drain and rollback |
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
```

See the [interoperability guide](docs/websocket.md#interoperability-checks) to run the Protobuf checks.

## Contributing

Found a dropped frame, delayed reply or unexpected interruption? [Report a reproducible case](https://github.com/aashsach/bloodstream/issues/new/choose) or [add a regression test](CONTRIBUTING.md). Use synthetic audio for shared examples.

---

Bloodstream is released under the [MIT License](LICENSE). Adapted upstream material, including the Protobuf wire schema, retains its [BSD 2-Clause notice](THIRD_PARTY_NOTICES).
