# Where Bloodstream uses other languages

[← README](../README.md) · [Build manifest](../package.blood) · [Runtime](runtime.md)

All application and test sources in [`app/`](../app) and [`core/`](../core) are Blood. The native executable runs without libcurl, Python, Node.js or Rust.

## Native executable

| Capability | Blood implementation | External dependency |
| --- | --- | --- |
| Provider HTTP | [Request encoding](../app/services/openai/http.blood), [streaming reactor](../app/services/openai/reactor.blood) and [mailbox](../app/services/openai/transport.blood) | Blood’s HTTP package and `tls.awslc` |
| Realtime WebSocket | [Socket driver](../app/realtime/socket.blood) and [session driver](../app/realtime/driver.blood) | Blood’s network, HTTP and TLS I/O packages, with `tls.awslc` |
| Microphone, speakers and echo cancellation | [Controller](../app/transports/local/device.blood), [callbacks](../app/transports/local/callbacks.blood) and [bindings](../app/transports/local/toolbox.blood) | macOS AudioToolbox, including AudioQueue and VoiceProcessingIO |
| PCM ring buffers | [Audio queues](../app/transports/local/pcm.blood) and [concurrency tests](../app/transports/local/pcm_tests.blood) | System memory and atomic operations. Linux links `libatomic`. |
| Optional speech detection | [Model adapter](../core/audio/silero.blood) and [inference tests](../app/transports/local/silero_tests.blood) | The native and Wasm targets share the default energy detector and [embedded Silero inference](native-vad.md) in Blood. |

## Native and Wasm trust boundaries

The [root manifest](../package.blood) grants the native application an explicit list of external symbols. Foreign code runs with the privileges of the process. Review any change to those symbols, the dependency lock or a callback layout together with its caller.

- **Device buffers.** [Main](../app/main.blood) grants `std.Unsafe` only in branches that install local hardware layers. The [AudioToolbox buffer helpers and callbacks](../app/transports/local/callbacks.blood) borrow framework-owned storage. They depend on the 64-bit Darwin ABI and a live, correctly aligned pointer from the OS. Queue copies check the data pointer and capacity. The voice unit expects one PCM16 mono buffer. [Device teardown](../app/transports/local/device.blood) signals closure and disposes the devices before releasing the shared context. The [device-free tests](../app/transports/local/pcm_tests.blood) cover short buffers, channel mismatches and ring ownership across threads.
- **Memory and concurrency.** The PCM rings pass a stable context address to the OS. `calloc` and `free` own the allocation, `memcpy` transfers PCM and `memset` fills silence. The two atomic functions publish and read positions in that shared storage. Each ring has a single producer and a single consumer.
- **TLS.** [Provider requests](../app/services/openai/reactor.blood) use Blood’s `tls` interfaces and system roots. The [Realtime socket](../app/realtime/socket.blood) also uses `tls.io`. The application selects `tls.awslc.Live`. Only [tls.awslc](https://github.com/anomalyco/blood/tree/v0.0.28/pkg/tls/awslc) receives `allow_ffi` to build its C shim and link pinned AWS-LC archives. [package.lock](../package.lock) records the exact Blood sources. A scanner warning about the TLS packages still warrants dependency review. Pinning the source does not establish an independent audit. See the [third-party notices](../THIRD_PARTY_NOTICES).
- **Wasm.** The [Wasm manifest](../wasm/package.blood) lists exported audio, booking and [configurable flow](../wasm/PROTOCOL.md) functions. The [module check](../wasm/check.mjs) verifies zero host imports. The JS host supplies device access and networking. A host with access to linear memory must be trusted with every stream sharing that instance.

## Optional clients and services

These components run outside the native executable.

| Feature | Files | Dependencies and role |
| --- | --- | --- |
| Bridge launcher and audio client | [`bridges/`](../bridges) · `__init__.py`, `__main__.py`, `client.py` | Python, asyncio, websockets and audioop. Starts the selected bridge and exchanges audio with the server. |
| WebRTC and RTVI | [webrtc.py](../bridges/webrtc.py), [rtvi.py](../bridges/rtvi.py) | Python, aiohttp, aiortc and PyAV handle SmallWebRTC signaling, media and voice events. |
| Playground and browser Realtime | [playground.py](../bridges/playground.py), [realtime.py](../bridges/realtime.py) | Python launches the local playground or brokers the SDP exchange for direct browser calls to OpenAI. |
| Wasm SDK | [JavaScript and TypeScript declarations](../sdk/) | The host schedules model, tool and speech callbacks, handles audio devices and can use provider callbacks. |
| Browser interface | [webrtc.html](../bridges/webrtc.html), [voice-monitor.js](../bridges/voice-monitor.js), [booking.js](../bridges/booking.js) | The page uses WebRTC and Web Audio. An AudioWorklet runs the Wasm detector and a separate module instance handles the offline booking demo. No npm build is required. |
| Room and phone bridges | [livekit.py](../bridges/livekit.py), [twilio.py](../bridges/twilio.py), [phone.py](../bridges/phone.py) | Python adapters for LiveKit, Twilio Media Streams and local SIP/RTP. |
| DSP microphone client | [frontend.py](../dsp/frontend.py), [microphone.py](../dsp/microphone.py) | Python, NumPy, sounddevice, Silero and websockets provide microphone capture, echo cancellation, noise suppression and speech detection. |
| OpenTelemetry export | [telemetry.py](../ops/telemetry.py) | A Python wrapper exports numeric turn summaries over OTLP/HTTP. Blood generates the underlying JSON logs. |

See the [bridge dependencies](../bridges/pyproject.toml), [DSP requirements](../dsp/requirements.txt) and [telemetry setup](telemetry.md) for installation details.

## Tests, examples and benchmarks

| Language | Files | Purpose |
| --- | --- | --- |
| Python | [`examples/check_*.py`](../examples), [`bridges/test_*.py`](../bridges), [test_dsp.py](../dsp/test_dsp.py), [check_telemetry.py](../ops/check_telemetry.py), [load_tests.py](../benchmarks/load_tests.py), [test_compare.py](../benchmarks/test_compare.py) | Checks covering protocols, providers, runtime behavior, audio, browser clients, telemetry and benchmark tooling. |
| Python | [turn.py](../examples/turn.py) | Example WebSocket client for one WAV turn. |
| Python | [`benchmarks/`](../benchmarks) · `compare.py`, `idle.py`, `interrupt.py`, `load.py`, `pipecat_reference.py`, `plot.py` | Engine comparisons, load and latency measurements, the Pipecat reference server and plots. |
| JavaScript | [client.js](../bridges/interop/client.js), [check.mjs](../bridges/interop/check.mjs) | Test browser interoperability using the Pipecat client SDK, SmallWebRTC transport, esbuild and Playwright. |
| JavaScript and TypeScript | [Wasm tests](../wasm/), [SDK tests](../sdk/) and [examples](../examples/wasm/) | Verify the WebAssembly audio and agent interfaces in Node and Chromium. |
| Rust | [main.rs](../benchmarks/flowcat/src/main.rs) | Flowcat reference server for the [comparison benchmark](flowcat.md). |

## Build and repository tooling

- Shell scripts [install Blood](../ops/compiler.sh) using `curl` and [package releases](../ops/package.sh).
- The [WebAssembly build script](../wasm/build.sh) locates the linker and invokes Blood.
- The [Dockerfile](../Dockerfile) builds the Linux image. [GitHub Actions](../.github/workflows/build.yml) runs shell commands for builds, tests, packaging and releases.
- Five shell hooks in `.beads/hooks/` support issue tracking at checkout, merge and commit or push time.
- Manifests, lockfiles, environment templates, editor and agent settings, documentation, licenses, images, and saved JSON, JSONL and SVG benchmark results are configuration or data. They add no executable language dependency to the server.
