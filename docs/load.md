# Streaming load in a single process

[Raw results](../benchmarks/load.jsonl) · [Driver](../benchmarks/load.py) · [Three-engine comparison](benchmarks.md)

A single release build served all connections on macOS ARM64 over IPv4 loopback. Each client sent one 20 ms PCM message followed by `turn_end` and received a paced 240 ms mock response. Every completed turn had to deliver exactly 11,520 bytes and a `turn_done` marker. Timers begin just before sending PCM. Percentiles use the nearest rank over all five rounds including the first.

| Connected clients | Turns | First audio p50 / p95 / p99, ms | Completion p99, ms | Peak sampled server RSS, MiB |
| ---: | ---: | ---: | ---: | ---: |
| 10 | 50 | 13.25 / 13.88 / 13.91 | 255.94 | 5.2 |
| 50 | 250 | 14.04 / 15.42 / 15.56 | 256.64 | 7.4 |
| 100 | 500 | 14.17 / 15.88 / 16.77 | 258.03 | 9.9 |
| 500 | 2,500 | 20.48 / 27.20 / 28.65 | 273.14 | 29.6 |

This earlier run admitted up to 32 concurrent handshakes and synchronized all clients before starting turns. It measures established sessions with mock inference. Python client scheduling contributes to measured latency. Memory and descriptors are sampled by one client after each turn, so a lower final descriptor count can reflect other clients already disconnecting.

The [differential benchmark](benchmarks.md) uses separate one-shot processes, a shorter response and a different timing boundary. Compare results within the same harness.

## Connection bursts

**20 bursts of 500 simultaneous opens completed 10,000 turns with zero resets and zero retries** on this machine. Each trial launched all clients together against a fresh release process. The [burst records](../benchmarks/load-burst.jsonl) include both binary digests, failed trials and the default ramp regression.

| Batch | Accept loop | Trials × clients | Retries allowed per client | TCP resets | Unrecovered clients | Completed turns |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| `before.0` | Earlier | 5 × 500 | 0 | 31 | 31 | 0 |
| `before.2` | Earlier | 5 × 500 | 2 | 28 | 0 | 2,500 |
| `after.0` | Revised | 5 × 500 | 0 | 0 | 0 | 2,500 |
| `after.2` | Revised | 5 × 500 | 2 | 0 | 0 | 2,500 |
| `after.more` | Revised | 10 × 500 | 0 | 0 | 0 | 5,000 |

The earlier server accepted at most 32 sockets per pass and slept for 1.5 ms after each pass. The [revised loop](../app/transports/websocket/stream.blood) drains pending connections up to the configured session limit and immediately processes the clients it accepted. Existing clients still get one processing step per pass. The listener requested a backlog of 1,024 on macOS ARM64 with `kern.ipc.somaxconn=128`. The system TCP listen-queue overflow counter stayed at zero during the paired runs. These observations tie the improvement to accept scheduling without identifying the exact kernel cause of each reset. Queue limits, CPU scheduling and deployment networks can change the result.

`admission_ms` measures the whole group's connection phase, including any retries. A failed connection prevents the entire batch from sending audio. The driver still records the failed group, runs any remaining trials and exits nonzero. All five `before.0` groups were incomplete. The separate `after.ramp` regression completed two turns per client at 10, 50, 100 and 500 clients with the default 32-handshake limit.

## Two-minute soak

Ten continuously connected clients completed 5,000 turns in 120.03 seconds. First audio was 13.33 ms at p50, 13.90 ms at p95 and 14.08 ms at p99. The server held 14 file descriptors throughout the sampled turns. RSS rose from 5,488,640 to 5,537,792 bytes, a 48 KiB increase. A longer run is needed to evaluate slow leaks.

## Reproduce

Use Python 3.11 or newer and enough open file descriptors for the session count in both the driver and server. The driver chooses an ephemeral port and sets the server cap to match each run.

```sh
blood build --release
uv run --with websockets==15.0.1 --with psutil python benchmarks/load.py
uv run --with websockets==15.0.1 --with psutil python benchmarks/load.py --sessions 10 --seconds 120
```

For the burst checks, use the same build and run the following commands. The first run allows no retries. The second allows up to two extra attempts per client on connection reset or abort during initial connection setup. The delay starts at 25–50 ms and doubles on each retry. The driver never retries HTTP upgrade rejections or replays audio.

```sh
uv run --with websockets==15.0.1 --with psutil==7.2.2 python benchmarks/load.py --burst --sessions 500 --rounds 1 --trials 5
uv run --with websockets==15.0.1 --with psutil==7.2.2 python benchmarks/load.py --burst --sessions 500 --rounds 1 --trials 5 --retries 2
uv run --with websockets==15.0.1 --with psutil==7.2.2 python benchmarks/load_tests.py
```

For the confirmation run, change the first command to `--trials 10`. For the earlier scheduling baseline, use `--binary /path/to/earlier/bloodstream` with a release build using the 32-accept loop. Keep the same driver for both builds.

## Three-minute run

With 50 clients opening concurrently on macOS ARM64, the mock server completed [37,500 turns](../benchmarks/load-extended.jsonl) in 180.06 seconds with no failed sessions or retries. First audio took 13.54 ms at p99 and full turns took 242.39 ms at p99. Sampled memory peaked at 7.52 MiB. These timings cover loopback transport and mock playback only.

```sh
uv run --with websockets==15.0.1 --with psutil python benchmarks/load.py --sessions 50 --burst --seconds 180
```
