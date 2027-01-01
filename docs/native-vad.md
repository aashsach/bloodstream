# Native Silero voice activity detection

Use `--silero` with `local-mock`, `local-openai` or `local-transcribe`. Bloodstream defaults to RMS energy detection. The [shared detector](../core/audio/silero.blood) runs [silero.blood](https://github.com/Heman10x-NGU/silero.blood) with embedded Silero VAD v6.3 weights. The native executable and Wasm module need no separate model installation or ONNX runtime.

On macOS, try a local microphone turn with simulated replies.

```sh
./bloodstream local-mock --silero
```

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

The fixture synthesizes a vowel with changing pitch, appends silence, verifies real model inference twice across a reset and writes one raw utterance. Run from the repository root after building the executable.

```sh
work=$(mktemp -d)
BLOOD_NO_VERDICT_CACHE=1 BLOODSTREAM_TEST_SILERO_PCM="$work/vowel.pcm" blood test -k 'Silero vowel'
./bloodstream local-mock --simulate --silero < "$work/vowel.pcm"
```

Expect `completed=1` on stdout. Headless mode accepts up to 60 seconds of 16 kHz mono signed little-endian PCM16 in complete 640-byte blocks. It appends silence to finish the last turn and uses simulated playback. Timing here reflects a simulated device clock. Omit `--silero` to test the RMS detector with the same input.
