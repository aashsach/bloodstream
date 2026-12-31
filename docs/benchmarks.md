# Bloodstream and Pipecat on loopback

[Back to Bloodstream](../README.md) · [Raw samples](../benchmarks/results.json) · [Harness](../benchmarks/compare.py) · [Pipecat reference](../benchmarks/pipecat_reference.py)

**Three wire traces matched byte for byte.** With scripted speech, chat and synthesis, Bloodstream delivered the first audio chunk in a median **0.153 ms** for one session and **0.347 ms** for four concurrent sessions. Pipecat's medians were **0.670 ms** and **0.887 ms** respectively.

These times capture the overhead of a warmed WebSocket pipeline on one machine. Both servers return 80 ms of silent PCM per mock turn. Live transcription, model inference, speech generation, microphones, playback and internet round trips are outside the measurement.

![Time from turn_end to first audio for every measured turn, grouped by engine, concurrency and trial](../benchmarks/latency.svg)

| Concurrent sessions | Server | Timed turns | Median first audio | p95 first audio | Server CPU / turn | Combined server RSS |
| ---: | --- | ---: | ---: | ---: | ---: | ---: |
| 1 | Bloodstream | 30 | 0.153 ms | 0.301 ms | 0.181 ms | 4.64 MiB |
| 1 | Pipecat | 30 | 0.670 ms | 1.425 ms | 0.903 ms | 75.91 MiB |
| 4 | Bloodstream | 120 | 0.347 ms | 0.673 ms | 0.202 ms | 18.58 MiB |
| 4 | Pipecat | 120 | 0.887 ms | 2.112 ms | 1.511 ms | 300.23 MiB |

## What matched

The client sends identical in-memory mono PCM16 at 16 kHz to each server. It checks every expected output against the fixture and compares the ordered wire messages between servers. Each timed turn also has to pass the output check.

| Fixture | Observed on both servers |
| --- | --- |
| Echo 80 ms of nonconstant PCM in one message | Two distinct 1,280-byte chunks, in order, with all samples preserved |
| Send audio, then `interrupt`, then `turn_end` | `error: empty turn` |
| Two successive turns on the same connection | Each returns two 1,920-byte silent PCM chunks at 24 kHz followed by `turn_done` |

The reference uses Pipecat's `SingleClientWebsocketServerTransport`, `PipelineWorker`, `WorkerRunner` and three `FrameProcessor` stages. Its serializer implements Bloodstream's explicit turn commands, including clearing pending input on interruption. The mock stages emit the same transcript, reply and PCM as Bloodstream and retain history. The comparison checks client-visible messages. It does not establish equivalence of internal events, Pipecat's native interruption handling or the full runtime.

## Measurement

- **Hardware** — Apple M5 Max, 18 CPU cores, 48 GiB RAM, macOS 27.3.1 on arm64. The host was shared with development work. Short timings are sensitive to scheduling.
- **Builds** — [Bloodstream fe0ceb3](https://github.com/aashsach/bloodstream/commit/fe0ceb32ba0b5b4114ca205ed517331ff221e143), Blood 0.0.28 with `--release`, and [Pipecat efd3772d3](https://github.com/pipecat-ai/pipecat/commit/efd3772d365f3e1d06d6aafbbe68ed603c2232a9), CPython 3.12.13, websockets 15.0.1, psutil 7.2.2. This is the original `mock` path, independent of the streaming provider adapters.
- **Concurrency** — One server process per connection on both sides. Four clients operate simultaneously in the same Python load generator. This measures four isolated sessions. It does not test multiplexing, saturation or maximum throughput.
- **Trials** — Three trials per configuration, alternating engine order. Each trial starts fresh servers, warms up each connection once, then sends ten turns per session. Turn groups start at least 120 ms apart to let both outputs drain. Each input is four 20 ms PCM packets sent back to back. WebSocket compression and client pings are disabled.
- **First audio** — Wall time on the client from just before sending `turn_end` to receipt of the first binary frame. It excludes startup, handshakes and sending the input audio. The median and nearest-rank p95 pool all timed turns for that configuration. The 30-sample p95 is sensitive to individual outliers.
- **CPU and memory** — psutil measures server user plus system CPU during the timed rounds, summed across servers and divided by the total timed turns. RSS is the sum of end-of-trial resident bytes across servers. It can count shared pages more than once. Both columns report the median of three trials and exclude the client. RSS is a snapshot, not a peak.

## Reproduce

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
