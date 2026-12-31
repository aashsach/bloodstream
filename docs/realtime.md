# OpenAI Realtime

The desktop CLI has two persistent microphone modes. On macOS, grant the terminal microphone permission and use headphones. Both modes send microphone audio to OpenAI and can incur charges. Export `OPENAI_API_KEY` in the environment first.

```sh
BLOODSTREAM_MAX_TURNS=2 ./bloodstream local-realtime
OPENAI_REALTIME_VAD=semantic_vad ./bloodstream local-realtime
./bloodstream local-transcribe
```

Ctrl-C stops capture. `BLOODSTREAM_MAX_TURNS` defaults to zero, which leaves the session running. A turn counts after playback drains or after a final transcript. Interrupted playback does not count.

## Speech to speech

`local-realtime` uses one [OpenAI WebSocket](https://developers.openai.com/api/docs/guides/realtime-websocket) for microphone input and speaker output. It converts 20 ms frames of mono PCM16 from 16 to 24 kHz, and streams 24 kHz PCM from the response to AudioQueue. The defaults are `OPENAI_REALTIME_MODEL=gpt-realtime-2.1`, `OPENAI_REALTIME_VOICE=marin` and `OPENAI_REALTIME_VAD=server_vad`. To let the model estimate whether you finished speaking, choose [semantic VAD](https://developers.openai.com/api/docs/guides/realtime-vad) as in the second command.

Server VAD automatically cancels an active response when new speech starts. The CLI discards queued output and [truncates the conversation item](https://developers.openai.com/api/docs/guides/realtime-conversations) to the completed playback buffers. It ignores late chunks with an old response ID. One audio item at a time is supported. An output backlog above 4 MiB ends the session.

## Transcription

`local-transcribe` follows the [transcription session protocol](https://developers.openai.com/api/docs/guides/realtime-transcription). It uses `OPENAI_REALTIME_STT_MODEL=gpt-live-transcribe` and manual audio commits. Local RMS detection defaults to `BLOODSTREAM_VAD_THRESHOLD=600` and `BLOODSTREAM_VAD_END_FRAMES=25` (500 ms of silence). It sends buffered speech with pre-roll and commits each detected utterance. The CLI prints transcript deltas and final text to stderr, each with a quoted item ID. Match by ID because final events may arrive out of order. Treat these logs as private.

## Transport and tests

Blood handles the WebSocket handshake, masked frames, ping replies and events. libcurl provides the underlying [nonblocking connection](https://curl.se/libcurl/c/CURLOPT_CONNECT_ONLY.html) and TLS verification using the fixed host `api.openai.com`. The CLI ignores `OPENAI_BASE_URL` for these modes. Connection failures, timeouts and disconnects start fresh sessions with backoff, up to three connection attempts per invocation. Reconnection discards queued playback, uncommitted audio and conversation history. API errors and failed TLS verification stop the command.

Build the CLI first. The following test uses dummy credentials, synthetic audio and a loopback WebSocket server. It checks the handshake, fragmented messages, reconnect, ping, barge-in, stale output suppression, transcript ordering, turn limits and error redaction. The fixture uses `--simulate` and sets `BLOODSTREAM_REALTIME_FIXTURE_PORT` internally. Only simulations accept a fixture port and no devices open during simulation.

```sh
uv run --no-project --with 'websockets>=14' python examples/check_realtime.py
```
