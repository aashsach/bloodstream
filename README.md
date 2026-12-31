<div align="center">

<img src="docs/assets/bloodstream.png" width="100%" alt="Bloodstream — red waveform and drop logo">

**A voice pipeline in [Blood](https://github.com/anomalyco/blood), one [Pipecat](https://github.com/pipecat-ai/pipecat) feature at a time.**

[Quick start](#quick-start) · [Inside a turn](#inside-a-turn) · [Pipecat compatibility](#pipecat-compatibility) · [Verification](#verification) · [WebSocket guide](docs/websocket.md) · [Contribute](CONTRIBUTING.md)

</div>

What does it take to get from a microphone to a spoken reply in Blood? Bloodstream is an experimental port of Pipecat's voice pipeline. You can trace a single turn through the whole stack, swap in a mock at any stage, and send audio through the same pipeline over a socket.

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

## Inside a turn

![A voice turn takes 16 kHz PCM through speech recognition, conversation history and synthesis to 24 kHz playback.](docs/assets/turn.svg)

The [voice pipeline](pipeline/pipeline.blood) fits on one line.

```blood
pub fn voice() -> Pipeline { Pipeline { stages: [.STT, .LLM, .TTS] } }
```

| Stage | Input | Output |
| --- | --- | --- |
| Speech recognition | Mono PCM16 audio | A transcript for the user turn |
| Language model | Transcript and session history | Assistant reply as text |
| Speech synthesis | Assistant reply | Mono PCM16 audio for playback |

If synthesis fails, the pipeline rolls back the exchange. The next request won't include a reply the user never heard.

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
| Pipeline | Ordered frames, reverse routing, cancellation, history rollback | One turn executes at a time |
| Local audio | Default microphone and speakers on macOS | Three-second capture, then playback |
| WebSocket | Raw PCM or Pipecat Protobuf, paced replies, graceful shutdown | One loopback client per process |
| Protobuf | Audio, text, transcription, message and interruption frames | Turn controls use plain text |
| Providers | Scripted STT, LLM and TTS, plus opt-in OpenAI HTTP adapters | Complete responses are buffered |
| Interruption | Discard audio before submitting a turn | Active requests and playback run to completion |

There is no automatic turn detection, resampling, WebRTC or telephony transport yet.

### Send a WAV through the server

Start `./bloodstream echo` in one terminal. In another, send a mono 16 kHz PCM16 WAV up to 60 seconds long.

```sh
uv run --no-project --with 'websockets>=15' python examples/turn.py input.wav echo.wav --echo
```

For a synthesized reply, switch to `./bloodstream mock` or `./bloodstream openai` and omit `--echo`. OpenAI mode sends audio and conversation data to the configured provider and can incur charges. See the [WebSocket guide](docs/websocket.md) for credentials, models, commands and wire format.

## Verification

**17 Blood tests passed** on macOS. A separate [loopback suite](examples/check_loopback.py) exercises the compiled executable with a Python WebSocket client and Pipecat's own Protobuf bindings.

| Check | What passed |
| --- | --- |
| [Pipeline](pipeline/pipeline_tests.blood) | Frame order in both directions, a capacity-one queue, cancellation, graceful drain and rollback |
| [Audio](audio/audio_tests.blood) and [devices](transports/local/audio_tests.blood) | WAV headers, partial chunks, timestamps, simulated microphone and speaker failures |
| [Wire format](serializers/protobuf_tests.blood) | Explicit zero timestamps, empty interruption frames and malformed input |
| [Native loopback](examples/check_loopback.py) | Byte-identical WAV echo, Python Protobuf round trips, paced output and listener teardown |
| [OpenAI adapters](services/openai/provider.blood) | Recovery from a simulated HTTP 429 followed by two turns with shared history |

The hardware tests use simulated devices. The HTTP tests use a local server and a dummy key. Physical playback and live OpenAI requests remain unverified.

```sh
blood check
BLOOD_NO_VERDICT_CACHE=1 blood test
blood lint
blood build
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

Bloodstream is an independent experiment. The native executable uses Blood's HTTP and Protobuf packages, system libcurl and macOS AudioToolbox. Python is used for the sample client and interoperability checks. See [Pipecat's BSD license](PIPECAT-LICENSE) for upstream attribution.
