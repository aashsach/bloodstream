# Silero microphone client

[← Bloodstream](../README.md) · [WebSocket protocol](websocket.md)

For voice detection without Python, see [native Silero](native-vad.md).

This optional Python client runs [Silero VAD](https://github.com/snakers4/silero-vad),
noise suppression and adaptive echo cancellation on the microphone host. It owns
turn detection and sends speech to Bloodstream over the raw WebSocket protocol.
The default Blood VAD and native audio commands work independently.

## Try it locally

Build Bloodstream, then start a mock server from the repository root.

```sh
./bloodstream stream-mock
```

In a second terminal, run the microphone client. The first run installs
dependencies through uv, including the model and CPU inference runtime in
[silero-vad-lite](https://pypi.org/project/silero-vad-lite/). Use CPython 3.10–3.14
and a default input/output device that supports 48 kHz mono duplex. On Linux,
sounddevice also needs PortAudio, commonly packaged as `libportaudio2`.

```sh
uv run --no-project --with-requirements dsp/requirements.txt python dsp/microphone.py
```

Allow microphone access, speak a sentence and pause. The mock server replies
with a short tone. Ctrl-C stops capture. Use `stream-openai` instead for
[configured providers](providers.md), which can incur charges. Omit `--vad`
and `--protobuf` on the server with this client. The code writes no recordings.
Speech, nearby pre-roll and trailing quiet audio leave the client during a turn.

The client defaults to `ws://127.0.0.1:8765/`. Use `--url wss://your-host/`
behind a TLS terminator for remote connections. If the server requires
authentication, export the same `BLOODSTREAM_TOKEN` in the client shell.
Only connect to a trusted server, which receives the token and audio.

## Processing and controls

- The audio callback captures 32 ms blocks and a matching reference of what
  it sent to playback. A low-pass FIR reduces both channels to 16 kHz.
- A normalized adaptive filter estimates a linear echo path over 256 ms.
  Spectral subtraction attenuates steady noise and adds one block of delay.
  Both filters pause adaptation during probable speech. Use `--no-echo` with
  headphones or `--no-suppression` to compare untreated background noise.
- Two consecutive Silero scores at or above `--threshold` (default 0.5)
  start transmission with up to 256 ms of buffered audio including onset.
  The client sends `turn_end` after `--quiet-frames` (default 16, or 512 ms)
  below 70% of the threshold, or after 57.6 seconds of continuous input.
- New speech clears queued playback and sends `interrupt` during generation.
  The client discards stale output until `interrupted`. Returned 24 kHz PCM
  is interpolated to the 48 kHz device clock. Capture backlog is bounded at
  eight blocks and queued playback at 500 ms. An overrun stops the client.

Echo cancellation takes time to adapt. Speaker clipping, Bluetooth delays and
simultaneous speech can cause missed speech or false interruptions. Start with
headphones or modest speaker volume. The synthetic tests below do not measure
performance in a particular room.

## Check without opening a device

```sh
uv run --no-project --with-requirements dsp/requirements.txt python dsp/test_dsp.py -v
```

The tests run the actual Silero model on a synthetic vowel and silence,
check attenuation of delayed echo and stationary noise, exercise interruption
and the turn limit, and use a mock server with a fixture token. Build the
binary first to include loopback. Set `DSP_SKIP_LOOPBACK=1` for signal-only
checks. No provider keys or audio hardware are needed.
