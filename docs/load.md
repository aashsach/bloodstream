# Streaming load in a single process

[Event-driven results](../benchmarks/event-load.jsonl) · [Driver](../benchmarks/load.py) · [Three-engine comparison](benchmarks.md)

A single release build served all connections on macOS ARM64 over IPv4 loopback. Each client sent one 20 ms PCM message followed by `turn_end` and received a paced 240 ms mock response. Every completed turn had to deliver exactly 11,520 bytes and a `turn_done` marker. Timers begin just before sending PCM. Percentiles use the nearest rank over all five rounds including the first.

## Event-driven dispatcher

All **8,305 turns** completed without a connection failure or retry on the [event-driven build](../benchmarks/event-streaming.json). Each group used a fresh server and allowed up to 32 concurrent handshakes. At 1,000 simultaneous connections, median first audio fell from 8.78 ms to **3.70 ms**, while p99 fell from 19.70 ms to **17.07 ms**. Sampled peak memory was within 0.05 MiB of the previous run.

| Clients | Turns | First audio p50 / p95 / p99, ms | Completion p50 / p95 / p99, ms | CPU ms / turn | Peak sampled RSS, MiB |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 5 | 0.35 / 0.43 / 0.43 | 241.47 / 241.57 / 241.57 | 1.400 | 5.28 |
| 10 | 50 | 0.53 / 1.05 / 1.08 | 241.60 / 242.13 / 242.26 | 0.480 | 5.77 |
| 50 | 250 | 1.46 / 3.29 / 3.59 | 241.81 / 243.93 / 244.24 | 0.228 | 7.92 |
| 100 | 500 | 2.24 / 3.61 / 4.02 | 241.91 / 243.80 / 244.13 | 0.236 | 10.45 |
| 500 | 2500 | 3.02 / 7.62 / 9.25 | 240.83 / 246.48 / 246.88 | 0.109 | 31.28 |
| 1000 | 5000 | 3.70 / 14.48 / 17.07 | 242.16 / 247.29 / 249.40 | 0.085 | 57.22 |

CPU includes startup and admission. RSS samples come from one client after each turn. Latencies include the Python driver's scheduling time. The six groups each ran once per build on the same shared Mac. The 1,000-client result measures established mock sessions, with external model calls and audio hardware excluded.

In a [separate connection test](../benchmarks/event-churn.jsonl), all 10,000 clients completed a turn without failures or retries. Each of the 20 trials launched a fresh process for 500 clients, with 32 concurrent handshakes.

### Interruptions

The [interruption driver](../benchmarks/interrupt.py) sends `interrupt` immediately after receiving the first 20 ms of PCM. It times receipt of the server's `interrupted` marker, then checks that no stale response arrives before an empty-turn error. The [200-cycle run](../benchmarks/event-interrupt.json) measured **0.05 / 0.06 / 0.09 ms** at p50 / p95 / p99 and 0.10 ms maximum. The server held six file descriptors at every sample. These figures exclude voice detection and physical speaker buffers.

### Idle CPU

The [idle driver](../benchmarks/idle.py) connects all clients, disables keepalive pings and gives the server 250 ms to settle. It measures server user and system CPU during five seconds of silence. After timing ends, every client sends a ping and verifies its reply. All clients responded in both runs.

| Silent connections | [Polling build](../benchmarks/event-idle-before.jsonl), % of one core | [Event-driven build](../benchmarks/event-idle.jsonl), % of one core |
| ---: | ---: | ---: |
| 1 | 0.71% | <0.01% |
| 100 | 7.43% | <0.01% |
| 1,000 | 39.86% | <0.01% |

At 1,000 connections the polling process used 1.993 CPU seconds during the measurement. The event-driven process used 0.000157 CPU seconds, close to the measurement floor. A silent connection sends no audio in this test. An open microphone streaming silence still generates socket and audio processing work.

### Reproduce the event-driven run

Set `py` to the [benchmark interpreter](flowcat.md#reproduce). Allow enough file descriptors for the client and server. To repeat the idle measurement against another executable, pass `--binary /path/to/bloodstream` to `idle.py`.

```sh
blood build --release
"$py" -B benchmarks/load.py --sessions 1 10 50 100 500 1000 --rounds 5
"$py" -B benchmarks/interrupt.py --cycles 200
"$py" -B benchmarks/idle.py
"$py" -B benchmarks/load.py --sessions 500 --rounds 1 --trials 20
```

## Earlier v0.4 polling dispatcher

The following [baseline](../benchmarks/v04-load.jsonl), connection lifecycle and three-minute run predate the switch to Blood's native readiness queue.

All **8,305 turns** completed across six client counts without any connection failures or retries. Each group used one fresh server process. At 1,000 simultaneous connections, first audio arrived in **8.78 ms** at the median and **19.70 ms** at p99. The workload uses scripted speech, chat and synthesis.

| Clients | Turns | First audio p50 / p95 / p99, ms | Completion p50 / p95 / p99, ms | CPU ms / turn | Peak sampled RSS, MiB |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 5 | 2.17 / 2.33 / 2.33 | 243.19 / 244.59 / 244.59 | 3.000 | 5.16 |
| 10 | 50 | 2.06 / 2.38 / 2.49 | 243.94 / 245.13 / 245.20 | 0.680 | 5.73 |
| 50 | 250 | 1.89 / 3.50 / 4.04 | 244.05 / 246.29 / 247.27 | 0.368 | 7.94 |
| 100 | 500 | 2.72 / 6.78 / 7.58 | 245.44 / 247.70 / 249.45 | 0.288 | 10.61 |
| 500 | 2500 | 7.21 / 18.91 / 22.93 | 249.28 / 260.04 / 265.49 | 0.191 | 31.31 |
| 1000 | 5000 | 8.78 / 17.02 / 19.70 | 249.36 / 256.57 / 257.60 | 0.116 | 57.17 |

The server ran on an Apple M5 Max using the same release executable as the [streaming comparison](../benchmarks/v04-streaming.json). Up to 32 handshakes ran concurrently. All clients connected before the first turn. The client measures time to first audio and receipt of `turn_done`. Python client scheduling contributes to both measurements.

CPU per turn divides total server user and system time, including startup and connection handling, by completed turns. CPU time is recorded to the nearest millisecond per run, which limits precision for small groups. Peak RSS is the largest server memory sample observed at the end of a turn by the first client. It can miss transient peaks. The [three-engine comparison](benchmarks.md) uses warmed, separate processes per connection and starts its timer at `turn_end`.

The dispatcher now advances up to eight ready steps per client before yielding. In the [same five-round check before that change](../benchmarks/v04-before-pump.jsonl), median first audio was 13.51 ms for one client and 15.26 ms for 100 clients. Each group ran only once per build. Tail latency varies with scheduling, as the difference between the 500- and 1,000-client rows illustrates.

### Previous interruption run

Across [200 consecutive interruptions](../benchmarks/v04-interrupt.json) on one connection, the marker arrived in **2.28 ms** at p50, **2.35 ms** at p95 and **2.38 ms** at p99. The slowest took 2.512 ms. All descriptor samples were five. The [driver](../benchmarks/interrupt.py) sends `interrupt` after receiving the first PCM chunk and waits for `interrupted`. A subsequent empty turn checks for stale audio or state before the next cycle. These figures exclude microphone detection and the time a playback device needs to clear its buffers.

### Connection lifecycle

All [100,000 sessions](../benchmarks/v04-lifecycle.jsonl) connected and completed one full turn each. There were zero connection failures and zero retries. Each of 200 trials used a fresh server, 500 clients and a limit of 32 concurrent handshakes. Across trials the server used 21.193 CPU seconds in total, or 0.212 ms per turn. Median sampled peak RSS was 31.08 MiB. The highest sampled peak was 31.34 MiB.

This exercises repeated startup, admission and teardown. The largest simultaneous group in this check was 500. The sustained run below measures one long-lived process.

### Sustained use

In the [three-minute run](../benchmarks/v04-soak.jsonl), 50 clients opened together and completed 36,950 turns in 180.16 seconds with no failures or retries. First audio took 2.30 / 2.51 / 2.64 ms at p50 / p95 / p99. Completion took 243.72 / 244.82 / 245.11 ms. The server used 12.073 CPU seconds, or 0.327 ms per turn.

Sampled RSS increased by 224 KiB from 7.91 MiB to a peak of 8.125 MiB. The file descriptor count started at 54, peaked at 54 and fell to 10 as clients disconnected. These short observations cannot rule out slow leaks. Compared with the [earlier three-minute run](#three-minute-run), first audio arrived sooner and fewer turns completed. The new dispatcher starts a fresh pacing clock for each reply, so a fast follow-up turn always gets the full playback interval.

### Reproduce v0.4

Use Python 3.12 with websockets 15.0.1 and psutil 7.2.2. The server and driver each need enough file descriptors for the largest group. Set `py` to the path of the [benchmark interpreter](flowcat.md#reproduce).

```sh
blood build --release
"$py" -B benchmarks/load.py --sessions 1 10 50 100 500 1000 --rounds 5
"$py" -B benchmarks/interrupt.py --cycles 200
"$py" -B benchmarks/load.py --sessions 500 --rounds 1 --trials 200
"$py" -B benchmarks/load.py --sessions 50 --burst --seconds 180
```

## Earlier streaming results

The [previous load run](../benchmarks/load.jsonl) used the same single-process workload.

| Connected clients | Turns | First audio p50 / p95 / p99, ms | Completion p99, ms | Peak sampled server RSS, MiB |
| ---: | ---: | ---: | ---: | ---: |
| 10 | 50 | 13.25 / 13.88 / 13.91 | 255.94 | 5.2 |
| 50 | 250 | 14.04 / 15.42 / 15.56 | 256.64 | 7.4 |
| 100 | 500 | 14.17 / 15.88 / 16.77 | 258.03 | 9.9 |
| 500 | 2,500 | 20.48 / 27.20 / 28.65 | 273.14 | 29.6 |

This earlier run admitted up to 32 concurrent handshakes and synchronized all clients before starting turns. It measures established sessions with mock inference. Python client scheduling contributes to measured latency. Memory and descriptors are sampled by one client after each turn, so a lower final descriptor count can reflect other clients already disconnecting.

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
