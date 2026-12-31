# OpenAI Realtime in a browser

[Bloodstream](../README.md) · [Local voice playground](transports.md) · [Native macOS Realtime](realtime.md)

Use a browser microphone and speakers for direct speech-to-speech calls with OpenAI. **Starting a call sends audio to OpenAI and incurs usage charges.** This mode uses OpenAI’s [WebRTC unified interface](https://developers.openai.com/api/docs/guides/realtime-webrtc/?api=realtime). The local Python launcher authenticates the call. The browser and OpenAI exchange audio and events directly. This path bypasses the native server, cascaded speech providers, RTVI and native audio filters.

## Start a call

Run from the repository root with Python 3.12, uv and an exported `OPENAI_API_KEY`. Keep this key in the server environment. If you use a private `.env` file, export its variables in a trusted shell before launching.

```sh
uv run --project bridges --locked --extra webrtc --python 3.12 python -m bridges playground --realtime
```

1. Copy the **local access code** printed in the terminal into the playground. Leave the terminal running. Add `--no-open` to print the URL without launching a browser.
2. Check that the page says **OpenAI Realtime**. Set echo cancellation, noise suppression or automatic gain under **Audio settings** before connecting.
3. Select **Start call** and allow microphone access. Speak after **Connected** appears. Pause for a spoken response. Speak again to interrupt, or press **Interrupt** to cancel generation and clear unplayed audio.
4. **Hang up** releases the microphone, closes the peer connection and asks the launcher to [end the upstream call](https://developers.openai.com/api/reference/resources/realtime/subresources/calls/methods/hangup/). Press Ctrl-C to terminate the launcher and request cleanup of any remaining call.

The local code permits one active call at a time. It expires for new calls 30 minutes after launch. Restart the launcher to rotate the code, or to recover if a browser crash left a call open. Treat the code as private. Keep the listener on loopback and avoid sharing the terminal output. Local code authentication is intended for a single developer on a trusted machine.

## Settings

| Server environment | Default | Purpose |
| --- | --- | --- |
| `OPENAI_REALTIME_MODEL` | `gpt-realtime-2.1` | Voice model |
| `OPENAI_REALTIME_VOICE` | `marin` | Generated voice |
| `OPENAI_REALTIME_VAD` | `server_vad` | Use `semantic_vad` for model-based turn detection |
| `OPENAI_STREAM_STT_MODEL` | `gpt-4o-mini-transcribe` | Input captions generated alongside the audio conversation |

Captions can differ from what the voice model heard and may arrive after the response. They can incur additional transcription charges. The transcript panel shows generated words, including words the browser may never play when interrupted. **Clear transcript** only clears the page display. A new call starts a new conversation.

The four timings measure browser event arrivals since OpenAI reported the end of speech. They cover input transcription, response creation, the output buffer starting and the buffer stopping. Network delay and speaker buffering affect what a person hears. The request uses a fixed OpenAI endpoint even if `OPENAI_BASE_URL` is set. The browser only receives the SDP answer and an opaque local identifier from the relay.

## Verify offline

The fixture uses aiortc, a synthetic microphone and headless Chromium with muted output. It exercises the real WebRTC media and event channels, local authentication, bad requests, redirect refusal, interruption and cleanup. No OpenAI account is needed.

```sh
uv run --project bridges --locked --extra webrtc --with playwright python -m playwright install chromium --only-shell
uv run --project bridges --locked --extra webrtc --with playwright python -B -m unittest -v bridges.test_browser_realtime
```
