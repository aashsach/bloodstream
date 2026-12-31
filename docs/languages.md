# Where Bloodstream uses other languages

[← README](../README.md) · [Build manifest](../package.blood) · [Runtime](runtime.md)

All application and test sources in [`app/`](../app) and [`core/`](../core) are Blood. The native executable runs without libcurl, Python, Node.js or Rust.

Outside these directories, the repository has **55 source files and scripts in other languages**. They include 39 Python files, 9 shell scripts including Git hooks, 5 JavaScript files, 1 HTML page and 1 Rust file. This inventory excludes build recipes, configuration, installed dependencies, generated outputs and the separate `pipecat/` and `flowcat/` checkouts.

## Native executable

| Capability | Blood implementation | External dependency |
| --- | --- | --- |
| Provider HTTP | [Request encoding](../app/services/openai/http.blood), [streaming reactor](../app/services/openai/reactor.blood) and [mailbox](../app/services/openai/transport.blood) | Blood’s HTTP package and `tls.awslc` |
| Realtime WebSocket | [Socket driver](../app/realtime/socket.blood) and [session driver](../app/realtime/driver.blood) | Blood’s network, HTTP and TLS I/O packages, with `tls.awslc` |
| Microphone, speakers and echo cancellation | [Controller](../app/transports/local/device.blood), [callbacks](../app/transports/local/callbacks.blood) and [bindings](../app/transports/local/toolbox.blood) | macOS AudioToolbox, including AudioQueue and VoiceProcessingIO |
| PCM ring buffers | [Audio queues](../app/transports/local/pcm.blood) and [concurrency tests](../app/transports/local/pcm_tests.blood) | System memory and atomic operations. Linux links `libatomic`. |
| Optional speech detection | [Model adapter](../app/transports/local/silero_model.blood) and [inference tests](../app/transports/local/silero_tests.blood) | System dynamic loader, [Silero VAD Lite and its ONNX model](native-vad.md). The default energy detector runs entirely in Blood. |

The [manifest](../package.blood) declares the native interfaces. Blood’s `tls.awslc` package compiles its own C adapter and statically links pinned AWS-LC libraries, so native builds still require a C toolchain. See [third-party notices](../THIRD_PARTY_NOTICES). The [WebAssembly module](../wasm/) uses Blood for resampling, energy detection, the agent runtime and scripted booking flow. Its host handles audio devices and networking.

## Optional clients and services

These run separately from the native executable. They account for **13 Python files** including an empty package marker, plus one browser page and two scripts.

| Feature | Files | Dependencies and role |
| --- | --- | --- |
| Bridge launcher and audio client | [`bridges/`](../bridges) · `__init__.py`, `__main__.py`, `client.py` | Python, asyncio, websockets and audioop. Starts the selected bridge and exchanges audio with the server. |
| WebRTC and RTVI | [webrtc.py](../bridges/webrtc.py), [rtvi.py](../bridges/rtvi.py) | Python, aiohttp, aiortc and PyAV handle SmallWebRTC signaling, media and voice events. |
| Playground and browser Realtime | [playground.py](../bridges/playground.py), [realtime.py](../bridges/realtime.py) | Python launches the local playground or brokers the SDP exchange for direct browser calls to OpenAI. |
| Browser interface | [webrtc.html](../bridges/webrtc.html), [voice-monitor.js](../bridges/voice-monitor.js), [booking.js](../bridges/booking.js) | The page uses WebRTC and Web Audio. An AudioWorklet runs the Wasm detector and a separate module instance handles the offline booking demo. No npm build is required. |
| Room and phone bridges | [livekit.py](../bridges/livekit.py), [twilio.py](../bridges/twilio.py), [phone.py](../bridges/phone.py) | Python adapters for LiveKit, Twilio Media Streams and local SIP/RTP. |
| DSP microphone client | [frontend.py](../dsp/frontend.py), [microphone.py](../dsp/microphone.py) | Python, NumPy, sounddevice, Silero and websockets provide microphone capture, echo cancellation, noise suppression and speech detection. |
| OpenTelemetry export | [telemetry.py](../ops/telemetry.py) | A Python wrapper exports numeric turn summaries over OTLP/HTTP. Blood generates the underlying JSON logs. |

See the [bridge dependencies](../bridges/pyproject.toml), [DSP requirements](../dsp/requirements.txt) and [telemetry setup](telemetry.md) for installation details.

## Tests, examples and benchmarks

| Language | Files | Purpose |
| --- | --- | --- |
| Python | [`examples/check_*.py`](../examples) (9), [`bridges/test_*.py`](../bridges) (6), [test_dsp.py](../dsp/test_dsp.py), [check_telemetry.py](../ops/check_telemetry.py), [load_tests.py](../benchmarks/load_tests.py), [test_compare.py](../benchmarks/test_compare.py) | 19 checks covering protocols, providers, runtime behavior, audio, browser clients, telemetry and benchmark tooling. |
| Python | [turn.py](../examples/turn.py) | Example WebSocket client for one WAV turn. |
| Python | [`benchmarks/`](../benchmarks) · `compare.py`, `idle.py`, `interrupt.py`, `load.py`, `pipecat_reference.py`, `plot.py` | Engine comparisons, load and latency measurements, the Pipecat reference server and plots. |
| JavaScript | [client.js](../bridges/interop/client.js), [check.mjs](../bridges/interop/check.mjs) | Test browser interoperability using the Pipecat client SDK, SmallWebRTC transport, esbuild and Playwright. |
| JavaScript | [wasm/check.mjs](../wasm/check.mjs) | Verify the WebAssembly audio and agent interfaces in Node and Chromium. |
| Rust | [main.rs](../benchmarks/flowcat/src/main.rs) | Flowcat reference server for the [comparison benchmark](flowcat.md). |

## Build and repository tooling

- Three shell scripts [install Blood](../ops/compiler.sh), [install Silero](../ops/install-silero.sh) and [package releases](../ops/package.sh). The first two download archives with the `curl` command.
- The [WebAssembly build script](../wasm/build.sh) locates the linker and invokes Blood.
- The [Dockerfile](../Dockerfile) builds the Linux image. [GitHub Actions](../.github/workflows/build.yml) runs shell commands for builds, tests, packaging and releases.
- Five shell hooks in `.beads/hooks/` support issue tracking at checkout, merge and commit or push time.
- Manifests, lockfiles, environment templates, editor and agent settings, documentation, licenses, images, and saved JSON, JSONL and SVG benchmark results are configuration or data. They add no executable language dependency to the server.
