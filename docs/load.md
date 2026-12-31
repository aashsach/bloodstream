# Streaming load in a single process

[Raw results](../benchmarks/load.jsonl) · [Driver](../benchmarks/load.py) · [Three-engine comparison](benchmarks.md)

A single release build served all connections on macOS ARM64 over IPv4 loopback. Each client sent one 20 ms PCM message followed by `turn_end` and received a paced 240 ms mock response. Every completed turn had to deliver exactly 11,520 bytes and a `turn_done` marker. Timers begin just before sending PCM. Percentiles use the nearest rank over all five rounds including the first.

| Connected clients | Turns | First audio p50 / p95 / p99, ms | Completion p99, ms | Peak sampled server RSS, MiB |
| ---: | ---: | ---: | ---: | ---: |
| 10 | 50 | 13.25 / 13.88 / 13.91 | 255.94 | 5.2 |
| 50 | 250 | 14.04 / 15.42 / 15.56 | 256.64 | 7.4 |
| 100 | 500 | 14.17 / 15.88 / 16.77 | 258.03 | 9.9 |
| 500 | 2,500 | 20.48 / 27.20 / 28.65 | 273.14 | 29.6 |

One earlier attempt to open 500 TCP connections at once hit connection resets. This driver admits up to 32 concurrent handshakes and synchronizes all clients before starting turns. The measurements describe established sessions. They do not establish a burst connection rate or capacity for real inference. Python client scheduling contributes to measured latency. Memory and descriptors are sampled by one client after each turn, so a lower final descriptor count can reflect other clients already disconnecting.

The [differential benchmark](benchmarks.md) uses separate one-shot processes, a shorter response and a different timing boundary. Compare results within the same harness.

## Two-minute soak

Ten continuously connected clients completed 5,000 turns in 120.03 seconds. First audio was 13.33 ms at p50, 13.90 ms at p95 and 14.08 ms at p99. The server held 14 file descriptors throughout the sampled turns. RSS rose from 5,488,640 to 5,537,792 bytes, a 48 KiB increase. A longer run is needed to evaluate slow leaks.

## Reproduce

Use Python 3.11 or newer and enough open file descriptors for the session count in both the driver and server. The driver chooses an ephemeral port and sets the server cap to match each run.

```sh
blood build --release
uv run --with websockets==15.0.1 --with psutil python benchmarks/load.py
uv run --with websockets==15.0.1 --with psutil python benchmarks/load.py --sessions 10 --seconds 120
```
