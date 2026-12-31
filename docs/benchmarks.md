# Loopback benchmarks

[Bloodstream](../README.md) · [Raw samples](../benchmarks/phase8.json) · [Harness](../benchmarks/compare.py) · [Rust adapter](../benchmarks/flowcat/src/main.rs) · [Python adapter](../benchmarks/pipecat_reference.py)

## Phase 8 three engines

**All three engines preserved the audio samples.** Ten fixtures also matched
byte for byte at the WebSocket message level. An eleventh fixture found a
difference when sending four 20 ms echo packets in succession. Bloodstream
and Flowcat returned four 640-byte messages. Pipecat grouped the same
samples into two 1,280-byte messages. Clients should use the sample count
to determine duration.

![Individual first-audio latencies across three trials on loopback](../benchmarks/phase8.svg)

| Sessions | Engine | Turns | First audio median / p95 (ms) | Completion median / p95 (ms) | CPU ms / turn | RSS MiB |
| ---: | --- | ---: | ---: | ---: | ---: | ---: |
| 1 | Bloodstream | 30 | 0.218 / 0.272 | 85.214 / 85.531 | 0.259 | 4.78 |
| 1 | Flowcat | 30 | 0.251 / 0.350 | 82.211 / 83.226 | 0.326 | 5.39 |
| 1 | Pipecat | 30 | 0.827 / 1.483 | 42.101 / 43.118 | 1.260 | 75.14 |
| 4 | Bloodstream | 120 | 0.320 / 0.639 | 85.114 / 85.435 | 0.168 | 19.12 |
| 4 | Flowcat | 120 | 0.368 / 0.674 | 82.144 / 82.864 | 0.275 | 21.61 |
| 4 | Pipecat | 120 | 1.185 / 1.857 | 42.608 / 43.371 | 1.873 | 300.17 |

Both clocks start just before sending `turn_end`. The first stops on receipt
of the first 40 ms chunk. Completion stops on receipt of `turn_done`.
Pipecat's reference sends this near the second chunk. Bloodstream and
Flowcat pace the final chunk before sending the marker. All three deliver
80 ms of silent audio. Completion time therefore reflects output scheduling
and cannot tell you when a listener hears the last sample.

| Exact traces | Check |
| --- | --- |
| `echo`, `echo_burst` | Preserve nonconstant PCM and its order for one 80 ms message or two reversed 40 ms blocks |
| `empty`, `interrupt`, `double_interrupt`, `empty_after_reply` | Emit an empty-turn error when no pending audio remains |
| `recover`, `long_turn` | Produce one full reply from a fresh sample after interruption and from a two-second input split into 100 packets |
| `queued_turns`, `two_turns` | Produce exactly two mock replies with each completion in order, with and without waiting between submissions |

Fixtures use deterministic processors with custom interruption handling in
the two reference adapters. They cover externally visible buffered `mock`
and `echo` behavior. They do not compare inference, VAD, mid-generation
cancellation or live transport latency.

Measurement used a shared Apple M5 Max on macOS 27.3.1. A Blood 0.0.28
release build was copied from the phase 8 working tree before measurement.
The report identifies the exact binary, Rust executable and Python adapter
by SHA-256. The benchmark used the pinned [Flowcat and Pipecat checkouts](flowcat.md#reproduce)
and the same process-per-session design described below. Each of three
trials rotated engine order, warmed each session once, then ran ten turns
per session with a minimum group interval of 120 ms. Small timing
differences are sensitive to host scheduling. The [single-server load
harness](../benchmarks/load.py) exercises a different workload.

### Repeat the comparison

Use the Python interpreter and Rust build from the [three-way setup](flowcat.md#reproduce).
Build the current checkout from the repository root, then run the harness.
This writes a fresh report under a temporary directory.

```sh
blood build --release
out=$(mktemp -d)
"$py" -B benchmarks/test_compare.py
"$py" -B benchmarks/compare.py --flowcat benchmarks/flowcat/target/release/flowcat-reference --output "$out/phase8.json"
"$py" -B benchmarks/plot.py "$out/phase8.json" > "$out/phase8.svg"
```

Add `--check-only` to skip timing and run the differential cases alone.

## Original two-engine run

[Original raw samples](../benchmarks/results.json)

**Three wire traces matched byte for byte.** With scripted speech, chat and synthesis, Bloodstream delivered the first audio chunk in a median **0.153 ms** for one session and **0.347 ms** for four concurrent sessions. Pipecat's medians were **0.670 ms** and **0.887 ms** respectively.

These times capture the overhead of a warmed WebSocket pipeline on one machine. Both servers return 80 ms of silent PCM per mock turn. Live transcription, model inference, speech generation, microphones, playback and internet round trips are outside the measurement.

![Time from turn_end to first audio for every measured turn, grouped by engine, concurrency and trial](../benchmarks/latency.svg)

| Concurrent sessions | Server | Timed turns | Median first audio | p95 first audio | Server CPU / turn | Combined server RSS |
| ---: | --- | ---: | ---: | ---: | ---: | ---: |
| 1 | Bloodstream | 30 | 0.153 ms | 0.301 ms | 0.181 ms | 4.64 MiB |
| 1 | Pipecat | 30 | 0.670 ms | 1.425 ms | 0.903 ms | 75.91 MiB |
| 4 | Bloodstream | 120 | 0.347 ms | 0.673 ms | 0.202 ms | 18.58 MiB |
| 4 | Pipecat | 120 | 0.887 ms | 2.112 ms | 1.511 ms | 300.23 MiB |

### What matched

The client sends identical in-memory mono PCM16 at 16 kHz to each server. It checks every expected output against the fixture and compares the ordered wire messages between servers. Each timed turn also has to pass the output check.

| Fixture | Observed on both servers |
| --- | --- |
| Echo 80 ms of nonconstant PCM in one message | Two distinct 1,280-byte chunks, in order, with all samples preserved |
| Send audio, then `interrupt`, then `turn_end` | `error: empty turn` |
| Two successive turns on the same connection | Each returns two 1,920-byte silent PCM chunks at 24 kHz followed by `turn_done` |

The reference uses Pipecat's `SingleClientWebsocketServerTransport`, `PipelineWorker`, `WorkerRunner` and three `FrameProcessor` stages. Its serializer implements Bloodstream's explicit turn commands, including clearing pending input on interruption. The mock stages emit the same transcript, reply and PCM as Bloodstream and retain history. The comparison checks client-visible messages. It does not establish equivalence of internal events, Pipecat's native interruption handling or the full runtime.

### Measurement

- **Hardware** — Apple M5 Max, 18 CPU cores, 48 GiB RAM, macOS 27.3.1 on arm64. The host was shared with development work. Short timings are sensitive to scheduling.
- **Builds** — [Bloodstream fe0ceb3](https://github.com/aashsach/bloodstream/commit/fe0ceb32ba0b5b4114ca205ed517331ff221e143), Blood 0.0.28 with `--release`, and [Pipecat efd3772d3](https://github.com/pipecat-ai/pipecat/commit/efd3772d365f3e1d06d6aafbbe68ed603c2232a9), CPython 3.12.13, websockets 15.0.1, psutil 7.2.2. This is the original `mock` path, independent of the streaming provider adapters.
- **Concurrency** — One server process per connection on both sides. Four clients operate simultaneously in the same Python load generator. This measures four isolated sessions. It does not test multiplexing, saturation or maximum throughput.
- **Trials** — Three trials per configuration, alternating engine order. Each trial starts fresh servers, warms up each connection once, then sends ten turns per session. Turn groups start at least 120 ms apart to let both outputs drain. Each input is four 20 ms PCM packets sent back to back. WebSocket compression and client pings are disabled.
- **First audio** — Wall time on the client from just before sending `turn_end` to receipt of the first binary frame. It excludes startup, handshakes and sending the input audio. The median and nearest-rank p95 pool all timed turns for that configuration. The 30-sample p95 is sensitive to individual outliers.
- **CPU and memory** — psutil measures server user plus system CPU during the timed rounds, summed across servers and divided by the total timed turns. RSS is the sum of end-of-trial resident bytes across servers. It can count shared pages more than once. Both columns report the median of three trials and exclude the client. RSS is a snapshot, not a peak.

### Reproduce the original baseline

Run from the current repository root with Blood, Git, uv and a C toolchain with libcurl installed. The following creates an isolated copy of each measured revision. The first setup requires network access. The benchmark itself only needs loopback and uses no API keys.

```sh
work=$(mktemp -d)
mkdir "$work/native"
git archive fe0ceb32ba0b5b4114ca205ed517331ff221e143 | tar -x -C "$work/native"
(cd "$work/native" && blood build --release)

git clone https://github.com/pipecat-ai/pipecat.git "$work/pipecat"
git -C "$work/pipecat" checkout --detach efd3772d365f3e1d06d6aafbbe68ed603c2232a9
uv sync --frozen --no-dev --project "$work/pipecat" --python 3.12.13
py="$work/pipecat/.venv/bin/python"
uv pip install --python "$py" psutil==7.2.2

"$py" -B benchmarks/compare.py --binary "$work/native/bloodstream" --output "$work/results.json"
"$py" benchmarks/plot.py "$work/results.json" > "$work/latency.svg"
```

For a fast regression check on your **current build**, keep the Python environment above and run these commands from the repository root.

```sh
blood build --release
"$py" -B benchmarks/compare.py --check-only
```

To vary the load, omit `--check-only` and set `--sessions 1 2 4 --trials 5 --turns 20`. Keep new reports separate from the checked-in samples so the published configuration remains reproducible.
