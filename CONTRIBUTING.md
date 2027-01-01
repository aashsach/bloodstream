# Contributing to Bloodstream

A good first contribution is a regression test for a voice turn. Try a final audio chunk shorter than 40 ms or an interruption before the assistant finishes speaking.

For vulnerabilities, follow the [private reporting and Blood scan instructions](SECURITY.md).

## Report a difference

[Open an issue](https://github.com/aashsach/bloodstream/issues/new/choose) with the command, expected frame sequence and actual output. Include your OS and `blood --version`. For audio issues, include the sample rate, channel count and chunk size. Use synthetic samples and remove credentials, recordings and private transcripts.

## Make a change

1. Follow the [quick start](README.md#quick-start) and work on a branch from `main`.
2. Add a focused test beside the affected code in a `*_tests.blood` file. Use [mock services](core/mock/mock.blood) or a [simulated device](app/transports/local/audio_tests.blood) so it runs offline.
3. Run the checks below. Include the [loopback suite](README.md#verification) for WebSocket, codec or HTTP changes.
4. Open a pull request describing the observable difference and what you tested. Update the [capabilities table](README.md#capabilities) when a capability changes.

```sh
blood check
blood test
blood lint
blood build
./bloodstream demo
```

Keep local reference checkouts out of commits and preserve upstream license notices when adapting code.
