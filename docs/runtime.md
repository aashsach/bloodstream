# Unified agent runtime

Use the streaming server to host ordinary voice conversations and booking agents together. A session owns its model state, provider request IDs, audio buffers and deadlines. Calls can overlap. Each session applies changes in order.

```sh
./bloodstream stream-mock --serve
```

Connect with a [WebSocket client](websocket.md) to `/events` for ordinary chat or `/booking/events` for the two-turn example. Choose the path when connecting. Each route uses the same access controls and audio protocol. On the booking route, send an utterance and `turn_end`, wait for `turn_done` and repeat. The offline demo simulates “morning” and “yes”. A successful second turn ends the session. The [Flow guide](flows.md) describes live and local modes.

## Who owns the work?

| Component | Responsibility |
| --- | --- |
| [Agent](../core/runtime/agent.blood) | Admit one active turn per session, issue task tickets, accept each result once, invalidate cancelled work and drain on shutdown. |
| [Timers](../core/runtime/timers.blood) | Use caller-provided monotonic timestamps. A named deadline can be replaced, cancelled, polled or consumed. Periodic ticks coalesce missed intervals. |
| [Dispatcher](../app/transports/websocket/dispatcher.blood) | Route socket, timer and worker notifications to the sessions that can make progress. |
| [Session scheduler](../app/transports/websocket/schedule.blood) | Select the next deadline and enable write notifications when a socket has unsent data. |
| [Flow adapter](../app/streaming/flow.blood) | Convert a transcript into a pending turn, request model decisions and validate each requested tool. |
| [Worker](../app/streaming/tools.blood) | Receive validated booking jobs through a bounded channel and return results. Only the dispatcher changes connection state. |
| [Realtime](../app/realtime/playback.blood) | Share the turn lifecycle and deadlines while keeping the native duplex socket and playback protocol. |

## One turn, from capture to commit

```mermaid
stateDiagram-v2
    [*] --> Ready
    Ready --> Listening: first audio
    Listening --> Responding: turn submitted
    state Responding {
        [*] --> Recognition
        Recognition --> Model: transcript ready
        Model --> Tool: validated call
        Tool --> Model: matching result
        Model --> Playback: speech ready
        Playback --> [*]: output drained
    }
    Responding --> Ready: commit
    Responding --> Ready: interrupt, failure or timeout discards draft
    Listening --> Ready: interrupt
    Ready --> [*]: close
```

The diagram shows the order of decisions. Recognition can start during capture, and the ordinary chat path can synthesize its first phrase while the model is still writing. On `end`, the server finishes a submitted turn and closes the connection. An explicit `cancel` abandons the turn and closes immediately.

A ticket identifies session, turn generation, task and kind. The dispatcher gives new connections monotonically increasing IDs. Tool results are routed by session ID even if another client disconnects and its array slot is reused. An interruption invalidates outstanding tickets. For example, if a caller interrupts a booking and restarts, a late tool result from the first attempt cannot change the new selection. An external write may already have happened. Use idempotent tools.

See the [lifecycle tests](../core/runtime/agent_tests.blood) for admission, cancellation and timer examples. The [pending turn API](flows.md#drive-a-turn-asynchronously) shows how to drive a custom graph.

## How the dispatcher wakes up

The WebSocket server uses Blood's standard library. `std.sys.Poll.Live` listens through kqueue on macOS and epoll on Linux. `std.sys.Poll.wait_timers` blocks until a socket becomes ready, a worker signals the queue or the earliest deadline expires. When all sessions are idle, the dispatcher can sleep until the next event.

- A readable socket wakes its session. The [client driver](../app/transports/websocket/stream.blood) checks input before advancing provider work. Write notifications stay enabled only while bytes are queued.
- Each client contributes one deadline to `std.sys.TimerHeap`. It covers handshake and idle timeouts, the turn budget, playback pacing and stalled writes. After a client disconnects, the last client can move into its slot. The scheduler moves that client's deadline and keeps its session ID stable.
- A worker returns a tool result through a bounded channel and calls `std.sys.Waker.wake()`. Multiple completions can share one wakeup. The dispatcher drains the channel and schedules each affected session once.
- The [HTTP worker](../app/services/openai/reactor.blood) owns the outbound HTTP/1.1 reactor. It wakes the dispatcher when response bytes, a completion or a failure arrive. The dispatcher returns a read command only after it consumes the previous chunk. Incoming interruptions retire the request ID, so late results cannot enter the next turn.

The ready queue holds session IDs. Each client gets up to eight steps per pass. Buffered work remaining at that point gets an immediate deadline so other clients have a chance to run first. Each reply has a fresh playback clock.

### Library choices

Blood 0.0.28 supplies both pollers. The WebSocket dispatcher waits for clients, timers and worker notifications. The HTTP worker drives `http.ClientReactorCore` on its own thread. [The mailbox](../app/services/openai/transport.blood) passes IDs between them. It limits queued uploads to 64 MiB and bounds the number of pending commands that can admit new uploads. Each request can hold one unread response chunk of up to 1,920 bytes in the mailbox. A slow consumer therefore pauses its own HTTP reads.

The worker caches DNS answers for 30 seconds and shares system trust roots across secure requests. A DNS cache miss uses the synchronous system resolver on the HTTP worker, so it can delay other provider requests. The dispatcher continues to process incoming audio, playback and interrupts. Buffered calls use `http.Client.Reactor`. Both paths use the AWS-LC backend for TLS 1.3.

Inspect the implementations in your installed toolchain with these commands.

```sh
blood show std.sys.Poll.Live
blood show std.sys.Poll.wait_timers
blood show std.sys.Waker
blood show http.Client.Reactor
```

A local microphone session uses the same streaming turn driver with inline in-memory booking actions. The text CLI and three-second recording demo retain synchronous wrappers. Realtime shares lifecycle primitives and uses a dedicated socket driver. Python bridges retain their own event loop.

## Limits and observability

- Set `BLOODSTREAM_TURN_TIMEOUT_MS` to 1–3,600,000. The default 120,000 ms runs from submission through playback. A timed-out turn is discarded and the next turn can start. The provider's HTTP timeout remains 60 seconds per request.
- A session can hold eight in-flight tickets and sixteen named timers. The streaming booking adapter permits a single outstanding tool per session. The WebSocket worker has a 64-job input queue and a 64-result queue. A full input queue fails the affected turn.
- A minute of continuous detected speech marks a segment. The cascaded recognizer can continue decoding without treating more speech as a new interruption. Unprocessed PCM is bounded to one minute and assembled transcript text to 64 KiB. Explicit turns remain limited to one minute.
- `BLOODSTREAM_JSON_LOGS=1` adds numeric session and generation IDs, active and peak task counts, cancellation and stale result counters and the turn's tool count. [Turn telemetry](telemetry.md) measures server-side audio drain. Device playback can finish later.

## Verification

Run `blood check`, `blood lint`, `blood test` and `blood build --release`. The [runtime fixture](../examples/check_runtime.py) holds a model request while another client finishes, interrupts a turn, lets a tentative transition time out and completes a fresh booking. The [mixed session check](../examples/check_mixed.py) synchronizes two turns across 32 chat and 32 booking clients. It checks each audio sample, task count, session ID and committed node.

```sh
uv run --no-project --with websockets==15.0.1 python -B examples/check_runtime.py
uv run --no-project --python 3.12 --with websockets==15.0.1 python -B examples/check_mixed.py
uv run --no-project --python 3.12 --with websockets==15.0.1 python -B examples/check_readiness.py
uv run --no-project --with websockets==15.0.1 --with psutil python -B benchmarks/interrupt.py
```
