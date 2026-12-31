# Bloodstream over WebSocket

[← Back to Bloodstream](../README.md)

Run `blood build` in the repository root first.

Choose a server below, then connect from another terminal. Each process serves one client and exits
on disconnect. Set `BLOODSTREAM_PORT` to change port 8765.

| Command | Behavior |
|---|---|
| `./bloodstream echo` | Return each incoming mono PCM16 message at 16 kHz |
| `./bloodstream mock` | Run scripted speech, chat and synthesis stages, returning 80 ms of silence |
| `./bloodstream openai` | Send each completed utterance to the configured speech, chat and synthesis endpoints |

Use a mono, 16 kHz signed 16-bit little-endian WAV up to 60 seconds long.
The [sample client](../examples/turn.py) uses Python and uv. Run it from the repository root.

```sh
# Echo server
uv run --no-project --with 'websockets>=15' python examples/turn.py input.wav echo.wav --echo
# Mock or OpenAI server
uv run --no-project --with 'websockets>=15' python examples/turn.py input.wav reply.wav
```

## Live provider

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
