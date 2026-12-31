# Bloodstream

A turn-based voice pipeline in Blood, porting a small subset of Pipecat.
The native executable uses Blood's HTTP and Protobuf packages plus a C bridge
to system libcurl. Python is only used for the sample client and interoperability checks.

## Run locally

Tested with Blood 0.0.28 on macOS. Install a C toolchain with libcurl headers
and libraries. The first package fetch needs network access.

```sh
blood pkg fetch
blood check
blood test
blood build
./bloodstream demo
```

The demo runs an in-memory conversation and prints the transcript, reply and
output audio size.

## Local microphone and speakers

The first milestone pairs the memory transport with a macOS AudioToolbox
transport. Both local modes use the default input and output devices, require
no API key, and keep audio in memory. Grant your terminal microphone access
when prompted. Start with a comfortable speaker volume.

```sh
./bloodstream local-echo
./bloodstream local
```

Each command captures one three-second utterance as 16 kHz mono PCM16 in
20 ms buffers, finishes recording, then plays the response and exits.

- `local-echo` plays the recording back unchanged to check both devices.
- `local` runs mock STT, chat and TTS. It prints a fixed conversation and
  plays a short 24 kHz audio fixture. The transcript is scripted regardless
  of what you say.

Hardware access only occurs in these two modes. The automated suite substitutes
a simulated device. Local audio currently supports macOS only, with one turn
per invocation and no simultaneous capture and playback.

## Optional WebSocket examples

For a WebSocket session, run one server command below,
then connect from another terminal. Each process serves one client and exits
on disconnect. Set `BLOODSTREAM_PORT` to change port 8765.

| Command | Behavior |
|---|---|
| `./bloodstream echo` | Return each incoming mono PCM16 message at 16 kHz |
| `./bloodstream mock` | Run scripted speech, chat and synthesis stages, returning 80 ms of silence |
| `./bloodstream openai` | Send each completed utterance to the configured speech, chat and synthesis endpoints |

Use a mono, 16 kHz signed 16-bit little-endian WAV up to 60 seconds long.
The sample client uses Python and uv.

```sh
# Echo server
uv run --no-project --with 'websockets>=15' python examples/turn.py input.wav echo.wav --echo
# Mock or OpenAI server
uv run --no-project --with 'websockets>=15' python examples/turn.py input.wav reply.wav
```

### Live provider

Set `OPENAI_API_KEY` in the server environment before running `./bloodstream openai`.
This mode sends audio, transcripts and conversation history to the provider
and can incur charges. Any local process able to connect can initiate requests.
Use on a trusted machine. The server binds to IPv4 loopback and rejects browser
Origin headers. It has no application authentication.

| Environment variable | Default |
|---|---|
| OPENAI_BASE_URL | `https://api.openai.com/v1` |
| OPENAI_STT_MODEL | `whisper-1` |
| OPENAI_LLM_MODEL | `gpt-4.1-mini` |
| OPENAI_TTS_MODEL | `gpt-4o-mini-tts` |
| OPENAI_VOICE | `alloy` |

Use a trusted HTTPS base URL without a trailing slash. For offline fixtures,
`http://127.0.0.1:PORT/v1` is also supported. Each request times out after
60 seconds. Responses are buffered with limits of 1 MiB for JSON and 8 MiB
for speech. History lasts for the session. Failed turns roll back their messages.

## Wire protocol

Connect to `ws://127.0.0.1:8765/` with a non-browser client. Send masked,
unfragmented binary messages containing raw mono PCM16 at 16 kHz. The server
paces outgoing audio in chunks of up to 40 ms, preserving the final partial
chunk. Voice replies use 24 kHz. Send commands as WebSocket text messages.

| Command | Result |
|---|---|
| `turn_end` | Submit buffered audio and receive binary output followed by `turn_done`, or a text `error: ...` |
| `interrupt` | Clear the unsubmitted utterance |
| `end` | Finish pending writes and close normally |
| `cancel` | Discard unsubmitted audio and close |

Wait for each reply before sending the next turn. Processing is sequential.
Commands cannot cut off an active provider request or playback. There is no
automatic turn detection, resampling or streaming synthesis.

Add `--protobuf` to the server command to wrap binary messages in Pipecat's
`Frame` envelope. Commands and completion markers remain plain text. The
codec supports audio, text, transcription, message and interruption frames.
Voice input accepts audio and interruption frames. Echo also routes text,
transcription and message payloads. Output frames are newly generated and
do not reuse input IDs. The sample WAV client uses raw mode only.

## Extend and test

`pipeline.voice()` composes STT, LLM and TTS. A pipeline accepts Start,
processes frames downstream in stage order or upstream in reverse order,
and closes on End or Cancel. Use `processors.Stage.Map` for a custom transform.
`memory.Transport.offer` reports full or closed queues. Drain and retry on
backpressure. `memory.run` handles a finite batch with a scoped producer.

To add a provider, implement the corresponding service in
`services/contracts.blood` as a Blood layer, following the mock examples.
Bind it in the executable's `provide` block and test it with the other two
mock layers. Return `services.Failure` with a safe client-facing reason.

```sh
blood check
BLOOD_NO_VERDICT_CACHE=1 blood test
blood lint
blood build
uv run --no-project --with protobuf --with 'websockets>=15' python -B examples/check_loopback.py
```

The optional loopback suite needs the reference checkout at `pipecat/` and
permission to bind local sockets. It runs the WAV client, checks paced echo,
Python Protobuf compatibility, shutdown, mock controls, rate-limit recovery
and two turns against a local HTTP fixture using a dummy key. After dependencies
are cached it can run with `uv run --offline`. Live provider calls are opt-in.

Reference revision `efd3772d3` of Pipecat is kept outside the tracked source.
See [Pipecat's BSD license](PIPECAT-LICENSE) for attribution.
