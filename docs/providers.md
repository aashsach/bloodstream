# Choose speech providers

[← Bloodstream](../README.md) · [WebSocket protocol](websocket.md)

The `openai`, `stream-openai` and `local-openai` modes let you choose recognition
and synthesis independently. OpenAI handles chat in every combination, so
`OPENAI_API_KEY` is required. The default uses OpenAI for all three stages.
These settings apply to the text pipeline. Direct speech-to-speech uses its
own session.

Set the selected keys in a private `.env` file, then launch a server. For example,
with `DEEPGRAM_API_KEY`, `OPENAI_API_KEY` and `CARTESIA_API_KEY` set:

```sh
(set -a && source ./.env && BLOODSTREAM_STT=deepgram BLOODSTREAM_TTS=cartesia ./bloodstream stream-openai)
```

| Stage | Selector | Credentials | Defaults |
| --- | --- | --- | --- |
| Recognition | `BLOODSTREAM_STT=openai` | `OPENAI_API_KEY` | `OPENAI_STT_MODEL=whisper-1` buffered, `OPENAI_STREAM_STT_MODEL=gpt-4o-mini-transcribe` streaming |
| [Recognition](https://developers.deepgram.com/reference/speech-to-text/listen-pre-recorded) | `BLOODSTREAM_STT=deepgram` | `DEEPGRAM_API_KEY` | `DEEPGRAM_MODEL=nova-3` |
| Chat | OpenAI | `OPENAI_API_KEY` | `OPENAI_LLM_MODEL=gpt-4.1-mini` |
| Synthesis | `BLOODSTREAM_TTS=openai` | `OPENAI_API_KEY` | `OPENAI_TTS_MODEL=gpt-4o-mini-tts`, `OPENAI_VOICE=alloy` |
| [Synthesis](https://elevenlabs.io/docs/api-reference/text-to-speech/stream) | `BLOODSTREAM_TTS=elevenlabs` | `ELEVENLABS_API_KEY` | `ELEVENLABS_MODEL=eleven_flash_v2_5`, `ELEVENLABS_VOICE_ID=JBFqnCBsd6RMkjVDRZzb` |
| [Synthesis](https://docs.cartesia.ai/api-reference/tts/bytes) | `BLOODSTREAM_TTS=cartesia` | `CARTESIA_API_KEY` | `CARTESIA_MODEL=sonic-3.6`, `CARTESIA_VOICE_ID=db6b0ed5-d5d3-463d-ae85-518a07d3c2b4` |

Choose voices available to your account. In the native `stream-openai` mode, Deepgram receives
WAV segments over HTTP and returns a final transcript per segment. Long turns
can upload before the end of speech. For interim transcripts use the [SDK gateway](#sdk-gateway).
OpenAI chat streams sentence fragments. Speech playback can start before the
full reply arrives. ElevenLabs requests `pcm_24000`. Cartesia uses API version
`2026-08-14` and raw `pcm_s16le`. All output is mono at 24 kHz.

## SDK gateway

The local gateway gives the [Wasm SDK](../sdk/README.md#connect-live-speech-providers) access to the native adapters. From the repository root, build both targets and start the gateway with keys in a private `.env`.

```sh
blood build --release
sh wasm/build.sh
(set -a && source ./.env && uv run --project bridges --locked --extra webrtc python -m bridges gateway)
```

The gateway listens on `http://127.0.0.1:8092`. It prints a temporary access code unless you set `BLOODSTREAM_TOKEN` (24–1024 printable ASCII characters without spaces). Pass this code to the SDK at runtime. Anyone with the code can make billable requests to all configured providers. Use a trusted local machine. Keep the code out of source files, URLs and logs. Restart to rotate a generated code.

The default allowed browser origin is `http://127.0.0.1:8080`. Set `BLOODSTREAM_GATEWAY_ORIGIN` to your application's exact origin, without a trailing slash. Node clients can omit Origin. The gateway limits concurrent requests to four.

| Operation | Gateway route | Input → output |
| --- | --- | --- |
| Buffered STT | POST `/api/transcribe/{openai,deepgram}` | 16 kHz mono PCM16LE → transcript |
| Chat with tools | POST `/api/chat/openai` | SDK model request → JSON with `reply` or `call` |
| Buffered TTS | POST `/api/speak/{openai,elevenlabs,cartesia}` | UTF-8 text → 24 kHz mono PCM16LE |
| Live STT | WS `/api/live/deepgram` | 20 ms audio frames → interim and final transcripts with word timings |

The SDK sends a bearer code for HTTP and authenticates in the first WebSocket message. Each buffered request starts a short-lived `bloodstream provider` worker with the selected provider's settings. Model and voice names come from the gateway environment. Provider selection comes from the SDK. Only the selected provider's key is required for an individual operation.

The gateway opens a [Deepgram live connection](https://developers.deepgram.com/reference/speech-to-text/listen-streaming) for each `deepgramLive()` session. Send continuous 20 ms frames, including silence, for up to 60 seconds. Call `finish()` to request the remaining results and wait for closure. The gateway stops a session after 80 seconds including setup and drain. Use `close()` to discard a session. Chat and synthesis return complete responses.

### Gateway verification

Run the end-to-end loopback tests after building both targets. They use fixture credentials and require Node 24+.

```sh
uv run --project bridges --locked --extra webrtc python -B -m unittest -v bridges.test_gateway
```

For an optional **billable live check**, start the gateway with Deepgram, Cartesia and ElevenLabs keys. In another terminal, set `BLOODSTREAM_TOKEN` to the local access code, then run the command below. It synthesizes a fixed sentence with each voice provider and verifies that Deepgram hears “ocean” over HTTP and WebSocket. No microphone is used.

```sh
node examples/wasm/check-live.mjs --live
```

## Data and failure handling

Live requests can incur charges. The selected recognizer receives microphone
audio, OpenAI receives transcripts and history, and the synthesizer receives
reply text. Interrupting cancels active streams, but cannot recall data already
sent. Requests have a 10-second connection timeout and a 60-second total
timeout per attempt. DNS and connection failures get one retry after 200 ms.
Timeouts, rate limits and HTTP failures do not trigger an automatic replay.
Per request, text responses are capped at 1 MiB and PCM at 8 MiB.

Override `OPENAI_BASE_URL`, `DEEPGRAM_BASE_URL`, `ELEVENLABS_BASE_URL` or
`CARTESIA_BASE_URL` only for trusted endpoints. Each receives the corresponding
API key. Include `/v1` for the first three, omit it for Cartesia and leave off
the trailing slash. Use HTTPS or `http://127.0.0.1:PORT` for local fixtures.

## Verify without credentials

After building the binary, run:

```sh
uv run --no-project --with 'websockets>=15' python examples/check_providers.py
```

The fixture runs both buffered and streaming modes with dummy credentials,
checks request formats, exercises retry and error handling, and verifies that
partial audio reaches the client before the HTTP response finishes. It uses
loopback only and never opens an audio device. It does not validate live account
entitlements or model availability.
