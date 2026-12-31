# Bloodstream over WebSocket

[← Back to Bloodstream](../README.md)

Run `blood build` in the repository root first.

Choose a server below, then connect from another terminal. By default each process serves one client and exits
on disconnect. Set `BLOODSTREAM_PORT` to change port 8765.

| Command | Behavior |
|---|---|
| `./bloodstream echo` | Return each incoming mono PCM16 message at 16 kHz |
| `./bloodstream mock` | Run scripted speech, chat and synthesis stages, returning 80 ms of silence |
| `./bloodstream openai` | Send each completed utterance to the configured speech, chat and synthesis endpoints |
| `./bloodstream stream-mock` | Stream a 240 ms tone, with interruption and optional VAD |
| `./bloodstream stream-openai` | Run overlapping chat and speech HTTP streams, with interruption and optional VAD |

Use a mono, 16 kHz signed 16-bit little-endian WAV up to 60 seconds long.
The [sample client](../examples/turn.py) uses Python and uv. Run it from the repository root.

```sh
# Echo server
uv run --no-project --with 'websockets>=15' python examples/turn.py input.wav echo.wav --echo
# Mock or OpenAI server, including stream-* without --vad
uv run --no-project --with 'websockets>=15' python examples/turn.py input.wav reply.wav
```

## Concurrent sessions

Use `./bloodstream stream-mock --serve` or `./bloodstream stream-openai --serve` for a persistent listener. Each session gets separate history, VAD, provider request IDs and output pacing. The [dispatcher](runtime.md#how-the-dispatcher-wakes-up) wakes on socket readiness, worker signals and deadlines. A slow handshake expires after five seconds and an idle client after 180 seconds. The default cap of 64 includes pending handshakes. Set `BLOODSTREAM_MAX_SESSIONS` from 1 to 1024. At capacity, up to eight additional sockets can wait for a request header to return HTTP 503. The listener pauses admission while those rejection slots and all conversation slots are occupied.

Set `BLOODSTREAM_TOKEN` to require an `Authorization: Bearer <token>` upgrade header. The optional bridges read the same environment variable. The simple WAV example assumes unauthenticated loopback. A streaming listener handles `GET /healthz` without a token and returns only `ok`. Use a persistent listener for health probes.

For external access read the [deployment guide](deploy.md). Use `BLOODSTREAM_JSON_LOGS=1` for [structured turn summaries](telemetry.md).

## Live provider

Bloodstream reads the process environment. To use a local file, copy
[.env.example](../.env.example) to `.env` if needed and set `OPENAI_API_KEY`
in `.env`. Run from the project root in Bash or Zsh.

```sh
(set -a && source ./.env && ./bloodstream stream-openai)
```

The subshell keeps the settings local to this run. Git ignores `.env`.
This mode sends audio, transcripts and conversation history to the provider
and can incur charges. By default, any local process able to connect can initiate requests.
Use on a trusted machine. The server binds to IPv4 loopback and rejects browser
Origin headers. Configure a bearer token on shared machines.

| Environment variable | Default |
|---|---|
| OPENAI_BASE_URL | `https://api.openai.com/v1` |
| OPENAI_STT_MODEL (buffered) | `whisper-1` |
| OPENAI_STREAM_STT_MODEL (streaming) | `gpt-4o-mini-transcribe` |
| OPENAI_LLM_MODEL | `gpt-4.1-mini` |
| OPENAI_TTS_MODEL | `gpt-4o-mini-tts` |
| OPENAI_VOICE | `alloy` |

Use a trusted HTTPS base URL without a trailing slash. For offline fixtures,
`http://127.0.0.1:PORT/v1` is also supported. Each request times out after
60 seconds. Responses have limits of 1 MiB for JSON or SSE and 8 MiB per speech
request. The buffered mode stores history for the session. Ordinary streaming sessions retain
12 completed pairs. Booking uses the [flow history budget](flows.md). Failed or interrupted replies do not enter streaming history.

## Wire protocol

Connect to `ws://127.0.0.1:8765/` with a non-browser client. Send masked,
unfragmented binary messages containing raw mono PCM16 at 16 kHz. The server
paces outgoing audio in chunks of up to 40 ms, preserving the final partial
chunk. Voice replies use 24 kHz. Send commands as WebSocket text messages.

| Command | Result |
|---|---|
| `turn_end` | Submit buffered audio and receive binary output followed by `turn_done`, or a text `error: ...` |
| `interrupt` | Clear pending input. Streaming modes also cancel active generation and respond with `interrupted` |
| `end` | Finish pending writes and close normally |
| `cancel` | Cancel the session and close |

The original `mock` and `openai` modes run sequentially. Wait for
`turn_done` before sending another utterance. They only process interruption
before submission.

### Opt-in voice events

Use `/booking` for the streaming booking example or `/booking/events` to also receive text and metrics. The [runtime guide](runtime.md) covers task ownership, timeouts and interruption. You can set the process default to booking with `--booking`.

On streaming servers, connect to `ws://127.0.0.1:8765/events` to receive JSON text frames interleaved with PCM and the existing text controls. Use the same authentication as the root endpoint. The default path keeps the original wire format. Only subscribe to events for trusted clients because they include transcript and assistant text.

| JSON `type` | Fields and timing |
| --- | --- |
| `user-started-speaking`, `user-stopped-speaking` | Emitted at automatic VAD boundaries with `--vad` |
| `user-transcription` | Replace interim `text` until `final` is true. Interim text depends on the STT provider. |
| `bot-llm-started`, `bot-llm-text`, `bot-llm-stopped` | Append each `text` delta. Generation can end before playback finishes. |
| `flow-node` | Booking only. Committed `node` and `ended` just before `turn_done`. |
| `metrics` | `data` contains the [turn summary](telemetry.md) just before `turn_done` |

An `interrupted` marker invalidates pending text and playback. The [browser bridge](transports.md) translates these messages into RTVI and derives bot speaking events from the first PCM packet and end of playback.

### Streaming and interruption

Streaming modes send binary audio in 20 ms chunks with a shorter final
chunk when needed. The first PCM may arrive before the last chat token.
A new binary audio message after submission starts a new turn immediately
in explicit mode. On `interrupted`, clients should discard any old audio
they have buffered. Already delivered samples cannot be recalled.

For hands-free operation, run `./bloodstream stream-mock --vad` or
`./bloodstream stream-openai --vad`. Send **one 20 ms frame per message**
(640 bytes at 16 kHz), including silence. Do not send `turn_end` or use
the whole-file client in this mode. Three voiced frames start a turn,
and 25 quiet frames end it by default. Only an actual speech onset
interrupts a reply. See the [VAD settings](../README.md#continuous-conversation).

Streaming modes can start sending segments of long utterances to the
transcription provider before `turn_end`. Discarding input does not undo
previous uploads. A server-side 10-second write stall closes the connection.

### Metrics

Each completed streaming turn writes a line to standard error. Durations
are cumulative milliseconds since submission (explicit `turn_end` or VAD
endpoint). Earlier audio capture and any recognition that overlapped it are
excluded. No transcripts or API keys are logged.

| Field | Meaning |
| --- | --- |
| `stt_ms` | Transcript assembled and ready for chat |
| `first_token_ms` | First nonempty chat delta |
| `first_audio_ms` | First PCM queued for output, before device or network latency |
| `total_ms` | Local speaker drain or final paced WebSocket write |
| `pcm_bytes` | Reply size, 48,000 bytes per second |
| `interrupted` | Running count of interrupted turns |

### Protobuf

Add `--protobuf` to the server command to wrap binary messages in Pipecat's
`Frame` envelope. Commands and completion markers remain plain text. The
codec supports audio, text, transcription, message and interruption frames.
Voice input accepts audio and interruption frames. Echo also routes text,
transcription and message payloads. Output frames are newly generated and
do not reuse input IDs. The sample WAV client uses raw mode only.

In streaming modes, tagged mono PCM16 input at 8–48 kHz is resampled per
message to 16 kHz. Use fixed 20 ms messages to keep sample counts exact.
The server accepts audio and interruption envelopes and sends 24 kHz PCM16.

## Interoperability checks

The suite needs uv, permission to bind loopback ports and a Pipecat checkout under `pipecat/`. If you already have that checkout, skip the clone and confirm its revision before comparing results.

```sh
git clone --revision=efd3772d365f3e1d06d6aafbbe68ed603c2232a9 https://github.com/pipecat-ai/pipecat.git pipecat
uv run --no-project --with protobuf --with 'websockets>=15' python -B examples/check_loopback.py
```

Once dependencies are cached, add `--offline` after `uv run`.
