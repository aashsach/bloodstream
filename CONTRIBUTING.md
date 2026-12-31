# Contributing to Bloodstream

A good first contribution is a small, reproducible difference between Bloodstream and [Pipecat](https://github.com/pipecat-ai/pipecat/tree/efd3772d365f3e1d06d6aafbbe68ed603c2232a9). For example, try a final audio chunk shorter than 40 ms or an interruption before a turn ends.

## Report a difference

[Open an issue](https://github.com/aashsach/bloodstream/issues/new/choose) with the command, expected frame sequence and actual output. Include your OS and `blood --version`. For audio issues, include the sample rate, channel count and chunk size. Use synthetic samples and remove credentials, recordings and private transcripts.

## Make a change

1. Follow the [quick start](README.md#quick-start) and work on a branch from `main`.
2. Add a focused test beside the affected code in a `*_tests.blood` file. Use [mock services](services/mock/mock.blood) or a [simulated device](transports/local/audio_tests.blood) so it runs offline.
3. Run the checks below. Include the [loopback suite](README.md#verification) for WebSocket, codec or HTTP changes.
4. Open a pull request describing the observable difference and what you tested. Update the [compatibility table](README.md#pipecat-compatibility) when a capability changes.

```sh
blood check
blood test
blood lint
blood build
./bloodstream demo
```

The Pipecat checkout is a local reference. Keep it out of commits and preserve the [upstream attribution](PIPECAT-LICENSE) when adapting code.
