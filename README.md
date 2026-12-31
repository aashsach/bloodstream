<div align="center">

<img src="docs/assets/bloodstream.png" width="100%" alt="Bloodstream — red waveform and drop logo">

**Build real-time voice agents in [Blood](https://github.com/anomalyco/blood).**

[Quick start](#quick-start) · [Talk to it](#continuous-conversation) · [Benchmarks](#benchmarks) · [Capabilities](#capabilities) · [Verification](#verification) · [WebSocket guide](docs/websocket.md) · [Contribute](CONTRIBUTING.md)

</div>

Speak, pause for a reply, then interrupt it mid-sentence. Bloodstream handles turn detection, streams speech and stops playback when you start talking again. Run it on your Mac or serve multiple conversations from one WebSocket process.

**Start offline.** The first demo runs in memory with scripted providers. No microphone, Python runtime, or API key required.

## Quick start

Tested on macOS and Linux ARM64 with Blood 0.0.28, a C toolchain and libcurl development headers. The first dependency fetch requires network access.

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
| OpenAI speech-to-speech on macOS | [`./bloodstream local-realtime`](docs/realtime.md) with optional semantic VAD |
| Persistent transcription on macOS | [`./bloodstream local-transcribe`](docs/realtime.md#transcription) |
| Mix speech providers | [Select Deepgram or OpenAI recognition and Cartesia, ElevenLabs or OpenAI synthesis](docs/providers.md). OpenAI handles chat. |
| Host several calls | [`./bloodstream stream-mock --serve --vad`](docs/websocket.md#concurrent-sessions) or use `stream-openai` with the selected providers |
| Connect a browser, room or phone | [WebRTC, LiveKit, Twilio and SIP/RTP bridges](docs/transports.md) |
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
| WebSocket | Raw PCM or Protobuf, explicit or automatic turns, streaming audio | Multi-session serving requires a streaming mode and `--serve` |
| Protobuf | Audio, text, transcription, message and interruption frames | Turn controls use plain text |
| Providers | OpenAI Realtime, OpenAI HTTP, Deepgram, ElevenLabs, Cartesia and mocks | Cascaded recognition transcribes segments. Direct Realtime modes use persistent sockets. |
| Audio | Mono PCM16 resampling between 8 and 48 kHz | Raw input expects 16 kHz, voice playback uses 24 kHz |

Long speech is divided at a quiet 20 ms interval near the four-second mark when at least five seconds are buffered. Each segment is transcribed independently, so words spanning a split can be misheard. Each optional WebRTC or telephony bridge handles one call.

### Send a WAV through the server

Start `./bloodstream echo` in one terminal. In another, send a mono 16 kHz PCM16 WAV up to 60 seconds long.

```sh
uv run --no-project --with 'websockets>=15' python examples/turn.py input.wav echo.wav --echo
```

For a synthesized reply, switch to `./bloodstream stream-mock` or `./bloodstream stream-openai` and omit `--echo`. OpenAI mode sends audio and conversation data to the configured provider and can incur charges. See the [WebSocket guide](docs/websocket.md) for credentials, models, commands and wire format.

## Benchmarks

One Bloodstream process served **500 concurrent WebSocket sessions** in a local [streaming load test](docs/load.md). The test opened connections in groups of up to 32 and waited for every client to connect before sending audio.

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

Separate smoke checks completed a three-second macOS hardware echo and an OpenAI streaming turn using synthetic speech. The live client received its first PCM after **3.79 s** and the full 1.2-second reply after **5.04 s**. This is one observation, measured from `turn_end`. Conversation quality on a physical microphone with live providers still needs listening tests.

```sh
blood check
BLOOD_NO_VERDICT_CACHE=1 blood test
blood lint
blood build
uv run --no-project --with 'websockets>=15' python -B examples/check_streaming.py
uv run --no-project --with 'websockets>=15' python -B examples/check_sessions.py
uv run --no-project --with 'websockets>=15' python -B examples/check_providers.py
uv run --no-project --with 'websockets>=15' python -B examples/check_realtime.py
```

See the [interoperability guide](docs/websocket.md#interoperability-checks) to run the Protobuf checks.

## Contributing

Found a dropped frame, delayed reply or unexpected interruption? [Report a reproducible case](https://github.com/aashsach/bloodstream/issues/new/choose) or [add a regression test](CONTRIBUTING.md). Use synthetic audio for shared examples.

---

Bloodstream adapts parts of Pipecat’s voice pipeline under its [BSD 2-Clause license](PIPECAT-LICENSE).
