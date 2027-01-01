# Bloodstream, Flowcat and Pipecat on loopback

[Current three-engine results](benchmarks.md#v04-three-engine-results) · [Original samples](../benchmarks/three-way.json) · [Rust adapter](../benchmarks/flowcat/src/main.rs) · [Driver](../benchmarks/compare.py)

## Original buffered comparison

**Bloodstream and Flowcat were close on this workload.** Across 450 warmed mock turns, both delivered the first PCM chunk in under 0.4 ms at the median. With four sessions the gap was 9 microseconds. The ranking flipped between trials at both concurrency levels. Treat this as a comparison of these particular pipelines on one Mac, not a ranking of languages or voice quality.

![Client-side first audio latency by engine, session count and trial](../benchmarks/three-way.svg)

| Sessions | Engine | Turns | Median first audio | p95 | CPU / turn | Combined RSS |
| ---: | --- | ---: | ---: | ---: | ---: | ---: |
| 1 | Bloodstream | 30 | 0.228 ms | 0.308 ms | 0.270 ms | 4.66 MiB |
| 1 | Flowcat | 30 | 0.270 ms | 0.349 ms | 0.414 ms | 5.41 MiB |
| 1 | Pipecat | 30 | 1.261 ms | 1.619 ms | 1.683 ms | 75.30 MiB |
| 4 | Bloodstream | 120 | 0.370 ms | 0.661 ms | 0.201 ms | 18.64 MiB |
| 4 | Flowcat | 120 | 0.379 ms | 0.684 ms | 0.336 ms | 21.59 MiB |
| 4 | Pipecat | 120 | 1.514 ms | 1.931 ms | 2.027 ms | 299.95 MiB |

## Which constructs transfer?

[Flowcat v0.1.1](https://github.com/AreevAI/flowcat/tree/9eb2999c3325859d0b9afd233b97f22774e577df) is an independent Rust implementation of Pipecat's design. The following mapping describes the code at that revision.

| Construct | Bloodstream | Flowcat |
| --- | --- | --- |
| Typed frames and direction | [Frame and Direction](../core/frames/frame.blood) | [Frame, Direction, AudioFrame](https://github.com/AreevAI/flowcat/blob/9eb2999c3325859d0b9afd233b97f22774e577df/flowcat-core/src/processor/frame.rs) plus metadata and intermediate events |
| Processing | [Ordered stages and transforms](../core/processors/processor.blood) | [FrameProcessor, Envelope and Link](https://github.com/AreevAI/flowcat/blob/9eb2999c3325859d0b9afd233b97f22774e577df/flowcat-core/src/processor/mod.rs) with asynchronous forwarding |
| Scheduling | [Pipeline](../core/pipeline/pipeline.blood) and a separate [streaming session](../app/streaming/session.blood) | [PipelineTask and PipelineRunner](https://github.com/AreevAI/flowcat/blob/9eb2999c3325859d0b9afd233b97f22774e577df/flowcat-core/src/pipeline/mod.rs) with channel-linked tasks and parallel branches |
| Conversation | [STT, chat and TTS layers](../core/contracts.blood) with per-session history | [Cascaded pipeline](https://github.com/AreevAI/flowcat/blob/9eb2999c3325859d0b9afd233b97f22774e577df/flowcat-core/src/pipeline/cascaded.rs) with separate user and assistant aggregators |
| Voice detection | [Energy threshold, pre-roll and silence](../core/audio/vad.blood) with [optional Silero](native-vad.md) | [VadAnalyzer and VadProcessor](https://github.com/AreevAI/flowcat/blob/9eb2999c3325859d0b9afd233b97f22774e577df/flowcat-core/src/audio/vad.rs) with optional Silero inference |
| Microphone and speaker | [macOS AudioToolbox](../app/transports/local/device.blood) | [Local transport stub](https://github.com/AreevAI/flowcat/blob/9eb2999c3325859d0b9afd233b97f22774e577df/flowcat-transports/src/local.rs) at this revision |

## What the numbers measure

Flowcat's [own benchmark](https://github.com/AreevAI/flowcat/blob/9eb2999c3325859d0b9afd233b97f22774e577df/bench/README.md) times μ-law echo. Its [stock WebSocket transport](https://github.com/AreevAI/flowcat/blob/9eb2999c3325859d0b9afd233b97f22774e577df/flowcat-transports/src/ws.rs) ignores text controls and uses a single carrier rate. To match our protocol, the adapter handles WebSockets with Tokio Tungstenite and runs a real Flowcat `PipelineTask` on a single-thread Tokio runtime. It uses custom deterministic STT, chat, TTS and output processors. The [Python reference](../benchmarks/pipecat_reference.py) uses equivalent scripted stages. Bloodstream runs its existing `mock` and `echo` modes.

All three passed the same byte-for-byte checks before timing. A nonconstant 80 ms echo arrived as two distinct 1,280-byte chunks in order. Interrupting buffered input yielded an empty-turn error. Two successive mock turns each returned two 1,920-byte silent chunks followed by `turn_done`. The Rust and Python adapters handle the interruption command themselves, so this check covers observable behavior only.

The client sends four 20 ms PCM16 mono packets at 16 kHz. Time starts just before sending `turn_end` and stops at the first received 24 kHz PCM message. Output pacing, serialization and scheduling differ by implementation. The measurement includes the loopback socket and client scheduling. It excludes connection setup, the initial upload, endpoint detection, live providers and physical playback. It does not exercise any engine's maximum concurrent call capacity.

- One process per session, one or four simultaneous clients, three fresh trials per configuration, one warm-up and ten measured turns per client per trial. The starting engine rotates each trial.
- Median and nearest-rank p95 pool each configuration's turns. CPU is summed server CPU time per turn. RSS is the sum of server snapshots at trial end and may count shared pages repeatedly. Both resource columns are medians across three trials.
- Shared Apple M5 Max host, arm64 macOS 27.3.1. Blood 0.0.28 and rustc 1.97.1 release builds. CPython 3.12.13, websockets 15.0.1 and psutil 7.2.2. Compare within this run because host load differs between runs.

## Reproduce

From the Bloodstream root, use the existing `flowcat/` checkout at the revision below or clone it if absent. Blood rejects symbolic links such as Flowcat's `CLAUDE.md` during automatic source discovery. Building a clean archive keeps the checkout intact and pins the measured native version.

```sh
work=$(mktemp -d)
mkdir "$work/native"
git archive edafa33ac6318a321b05d26904f32cb0e63303e9 | tar -x -C "$work/native"
(cd "$work/native" && blood build --release)

# Skip cloning if the checkout is present. Verify the revision either way.
test -d flowcat || git clone -c core.symlinks=false --revision=9eb2999c3325859d0b9afd233b97f22774e577df https://github.com/AreevAI/flowcat.git flowcat
test "$(git -C flowcat rev-parse HEAD)" = 9eb2999c3325859d0b9afd233b97f22774e577df
cargo build --locked --release --manifest-path benchmarks/flowcat/Cargo.toml

git clone --revision=efd3772d365f3e1d06d6aafbbe68ed603c2232a9 https://github.com/pipecat-ai/pipecat.git "$work/pipecat"
uv sync --frozen --no-dev --project "$work/pipecat" --python 3.12.13
py="$work/pipecat/.venv/bin/python"
uv pip install --python "$py" psutil==7.2.2

"$py" -B benchmarks/compare.py --binary "$work/native/bloodstream" \
  --flowcat benchmarks/flowcat/target/release/flowcat-reference \
  --output "$work/three-way.json"
"$py" benchmarks/plot.py "$work/three-way.json" > "$work/three-way.svg"
```

Use `--check-only` for just the differential fixtures. Omitting `--flowcat` keeps the original two-engine comparison.
