<div align="center">

<img src="docs/assets/bloodstream.png" width="100%" alt="Bloodstream — red waveform and drop logo">

**A voice pipeline in [Blood](https://github.com/anomalyco/blood), one [Pipecat](https://github.com/pipecat-ai/pipecat) feature at a time.**

[Quick start](#quick-start) · [Talk to it](#continuous-conversation) · [Benchmarks](#benchmarks) · [Pipecat compatibility](#pipecat-compatibility) · [Verification](#verification) · [WebSocket guide](docs/websocket.md) · [Contribute](CONTRIBUTING.md)

</div>

Speak, pause for a reply, then interrupt it mid-sentence. Bloodstream is an experimental port of Pipecat's voice pipeline with continuous macOS audio, streaming OpenAI services and a WebSocket interface. You can test each stage with synthetic audio before connecting a microphone.

**Start offline.** The first demo runs in memory with scripted providers. No microphone, Python runtime, or API key required.

## Quick start

Tested on macOS with Blood 0.0.28, a C toolchain and libcurl development headers. The first dependency fetch requires network access.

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

## Inside a turn

![A voice turn takes 16 kHz PCM through speech recognition, conversation history and synthesis to 24 kHz playback.](docs/assets/turn.svg)

The [basic pipeline](pipeline/pipeline.blood) fits on one line.

```blood
pub fn voice() -> Pipeline { Pipeline { stages: [.STT, .LLM, .TTS] } }
```

| Stage | Input | Output |
| --- | --- | --- |
| Speech recognition | Mono PCM16 audio | A transcript for the user turn |
| Language model | Transcript and session history | Assistant reply as text |
| Speech synthesis | Assistant reply | Mono PCM16 audio for playback |

The [streaming session](streaming/session.blood) runs capture, chat and synthesis concurrently. It sends completed audio segments for transcription, reads text deltas, and starts synthesizing the first phrase while chat continues generating. Voice activity detection (VAD) uses 60 ms of onset and up to 200 ms of pre-roll.

When speech resumes, the [local loop](streaming/microphone.blood) stops queued playback and cancels outstanding requests. Only completed exchanges enter the next prompt. The session retains the last 12 pairs. A canceled request may already have consumed provider tokens.

Three transports share the same frame types. [Memory](transports/memory/memory.blood) uses a bounded queue, [local audio](transports/local/audio.blood) captures 20 ms buffers, and [WebSocket](transports/websocket/session.blood) paces output in chunks of up to 40 ms.

<details>
<summary><strong>Build a provider or processor</strong></summary>

Implement one of the [service interfaces](services/contracts.blood) as a Blood layer. The [mock providers](services/mock/mock.blood) are the smallest examples. Bind your layer in the `provide` block in [main.blood](main.blood) and keep the other two services mocked. Return `services.Failure` with a message safe to show the client.

Use [`processors.Stage.Map`](processors/processor.blood) for a frame transform. A pipeline starts with `Start`, routes downstream frames in stage order and upstream frames in reverse, then closes on `End` or `Cancel`. For a finite batch, `memory.run` handles backpressure. If you manage the queue yourself, `offer` returns false when full or closed. Drain before retrying a full queue.

</details>

## Pipecat compatibility

The reference is [Pipecat at `efd3772d3`](https://github.com/pipecat-ai/pipecat/tree/efd3772d365f3e1d06d6aafbbe68ed603c2232a9). Bloodstream implements a turn-based subset.

| Area | Working today | Current boundary |
| --- | --- | --- |
| Pipeline | Ordered frames, reverse routing, bounded queues, interruption, history rollback | One active reply per conversation |
| Local audio | Continuous microphone and speaker queues on macOS, energy VAD and barge-in | Default devices, no acoustic echo cancellation |
| WebSocket | Raw PCM or Pipecat Protobuf, explicit or automatic turns, streaming audio | One loopback connection per process |
| Protobuf | Audio, text, transcription, message and interruption frames | Turn controls use plain text |
| Providers | Mock and OpenAI HTTP, streaming transcription events, chat tokens and PCM | Segmented WAV input, no persistent realtime inference socket |
| Audio | Mono PCM16 resampling between 8 and 48 kHz | Raw input expects 16 kHz, voice playback uses 24 kHz |

Long speech is divided at a quiet 20 ms interval near the four-second mark when at least five seconds are buffered. Each segment is transcribed independently, so words spanning a split can be misheard. WebRTC and telephony are outside this implementation.

### Send a WAV through the server

Start `./bloodstream echo` in one terminal. In another, send a mono 16 kHz PCM16 WAV up to 60 seconds long.

```sh
uv run --no-project --with 'websockets>=15' python examples/turn.py input.wav echo.wav --echo
```

For a synthesized reply, switch to `./bloodstream stream-mock` or `./bloodstream stream-openai` and omit `--echo`. OpenAI mode sends audio and conversation data to the configured provider and can incur charges. See the [WebSocket guide](docs/websocket.md) for credentials, models, commands and wire format.

## Benchmarks

[**Bloodstream vs Flowcat vs Pipecat**](docs/flowcat.md) compares 450 mock turns on the same host. With four concurrent sessions, median first audio took 0.370 ms in Bloodstream, 0.379 ms in Flowcat and 1.514 ms in Pipecat. The two native engines traded places across trials. The report maps their frame, processor and transport APIs and explains the Rust protocol adapter.

The earlier [comparison with Pipecat](docs/benchmarks.md) covers **300 timed mock turns** and three matching wire traces. In a warmed single-session run on an Apple M5 Max, median time from `turn_end` to the first audio chunk was **0.153 ms** for Bloodstream and **0.670 ms** for Pipecat. These are local mock pipeline timings. They exclude model inference, microphone capture and internet latency.

[![First audio latency for one and four concurrent mock sessions](benchmarks/latency.svg)](docs/benchmarks.md)

See the [raw samples](benchmarks/results.json) and [reproduction steps](docs/benchmarks.md#reproduce) for the pinned builds, CPU, memory, p95 timings and limitations.

## Verification

**35 Blood tests passed** on macOS. A separate [loopback suite](examples/check_loopback.py) exercises the compiled executable with a Python WebSocket client and Pipecat's own Protobuf bindings.

| Check | What passed |
| --- | --- |
| [Pipeline](pipeline/pipeline_tests.blood) | Frame order in both directions, a capacity-one queue, cancellation, graceful drain and rollback |
| [Audio](audio/audio_tests.blood) and [devices](transports/local/audio_tests.blood) | WAV headers, partial chunks, timestamps, simulated microphone and speaker failures |
| [Wire format](serializers/protobuf_tests.blood) | Explicit zero timestamps, empty interruption frames and malformed input |
| [Native loopback](examples/check_loopback.py) | Byte-identical WAV echo, Python Protobuf round trips, paced output and listener teardown |
| [OpenAI adapters](services/openai/provider.blood) | Recovery from a simulated HTTP 429 followed by two turns with shared history |

The [streaming checks](examples/check_streaming.py) keep the chat response open until the client receives PCM, verify cancellation of a stalled transcription, and check turn history after a retry. They run offline with simulated services. The [microphone tests](streaming/session_tests.blood) use a simulated device.

Separate smoke checks completed a three-second macOS hardware echo and an OpenAI streaming turn using synthetic speech. The live client received its first PCM after **3.79 s** and the full 1.2-second reply after **5.04 s**. This is one observation, measured from `turn_end`. Conversation quality on a physical microphone with live providers still needs listening tests.

```sh
blood check
BLOOD_NO_VERDICT_CACHE=1 blood test
blood lint
blood build
uv run --no-project --with 'websockets>=15' python -B examples/check_streaming.py
```

<details>
<summary><strong>Reproduce the Python interoperability checks</strong></summary>

The suite needs uv, permission to bind loopback ports and a Pipecat checkout under `pipecat/`. If you already have that checkout, skip the clone and confirm its revision before comparing results.

```sh
git clone --revision=efd3772d365f3e1d06d6aafbbe68ed603c2232a9 https://github.com/pipecat-ai/pipecat.git pipecat
uv run --no-project --with protobuf --with 'websockets>=15' python -B examples/check_loopback.py
```

Once dependencies are cached, add `--offline` after `uv run`.

</details>

## Contributing

Found a frame that behaves differently in Pipecat? [Report a reproducible case](https://github.com/aashsach/bloodstream/issues/new/choose) or [add a regression test](CONTRIBUTING.md). Synthetic audio is ideal for sharing examples.

---

Bloodstream is an independent experiment. The native executable uses Blood's HTTP and Protobuf packages, system libcurl and macOS AudioToolbox. Python is used for the sample client, interoperability checks and benchmarks. See [Pipecat's BSD license](PIPECAT-LICENSE) for upstream attribution.
