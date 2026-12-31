# Native Silero voice activity detection

Use `--silero` to detect speech locally in `local-mock`, `local-openai` or `local-transcribe`. The executable loads the model on demand and processes audio on the local controller thread. The normal build and the default RMS detector work without installing anything extra.

## Install

Run from the repository root or an unpacked release. The installer requires `sh`, `curl`, `shasum` and `unzip`. Neither installation nor native inference requires Python.

```sh
sh ops/install-silero.sh
./bloodstream local-mock --silero
```

The first command downloads a platform-specific [Silero VAD Lite 0.4.0 archive](https://pypi.org/project/silero-vad-lite/0.4.0/), checks its pinned SHA-256 digest and extracts only the native libraries, ONNX model and license notices. It installs under `$HOME/.local/share/bloodstream/silero-0.4.0` and refuses to overwrite an existing directory. Keep the hidden `.dylibs` directory on macOS. Use a private directory you trust because the program loads native code from it.

The installer supports Apple Silicon, Intel macOS and glibc Linux x86-64. On Linux use the headless check below. Hardware microphone and speaker capture use macOS AudioQueue. There is no pinned Linux ARM64 archive for this version. To choose another install location, use an absolute path.

```sh
export BLOODSTREAM_SILERO_DIR="$HOME/.local/share/my-voice-app/silero"
sh ops/install-silero.sh "$BLOODSTREAM_SILERO_DIR"
```

If you request Silero and loading fails, the program exits before recording. Check that the model and libraries are from the same archive and match your machine.

## Control turn detection

| Setting | Default | Effect |
| --- | ---: | --- |
| `BLOODSTREAM_SILERO_THRESHOLD` | 500 | Minimum speech probability in thousandths, 1–1000. Raise it to reduce false starts. |
| `BLOODSTREAM_VAD_END_FRAMES` | 25 | Consecutive quiet 20 ms frames before submission. The default waits 500 ms. |

Silero consumes successive windows of 512 samples at 16 kHz, each lasting 32 ms. The adapter keeps every sample and holds the latest probability between windows. Bloodstream still counts 20 ms frames, confirms onset over three frames and preserves up to 200 ms of pre-roll. `BLOODSTREAM_VAD_THRESHOLD` controls the default RMS detector.

The following modes send detected speech to configured providers and can incur charges. Set the [required keys](providers.md) first.

```sh
./bloodstream local-openai --silero
./bloodstream local-transcribe --silero
```

[Realtime speech-to-speech](realtime.md) uses OpenAI turn detection. The optional [DSP microphone client](dsp.md) includes noise suppression and echo cancellation. The native Silero flag controls speech detection alone.

## Check without devices

The fixture synthesizes a vowel with changing pitch, appends silence, verifies real model inference twice across a reset and writes one raw utterance. Run after installation with a built binary.

```sh
root="${BLOODSTREAM_SILERO_DIR:-$HOME/.local/share/bloodstream/silero-0.4.0}"
work=$(mktemp -d)
cc -std=c11 -Wall -Wextra -Werror app/transports/local/silero_test.c -ldl -lm -o "$work/check-vad"
"$work/check-vad" "$root" --pcm > "$work/vowel.pcm"
./bloodstream local-mock --simulate --silero < "$work/vowel.pcm"
```

Expect `completed=1` on stdout. Headless mode accepts up to 60 seconds of 16 kHz mono signed little-endian PCM16 in complete 640-byte blocks. It appends silence to finish the last turn and uses simulated playback. Timing here reflects a simulated device clock. Omit `--silero` to test the RMS detector with the same input.

## Release packaging

Run `sh ops/package.sh macos-arm64` after building the release executable from a committed revision. Use `linux-x86_64` or `linux-arm64` for the matching Linux build. The release includes the installer, sources and synthetic test. Model binaries stay outside Git and the release archive. Install the matching model on each supported host after extraction. When deploying offline, transfer the complete verified install directory with its notices from a machine of the same platform and set `BLOODSTREAM_SILERO_DIR` on the target.
