# Build a podcast assistant with Bloodstream

Follow one show from the first idea to a recorded opening line. Each numbered example runs locally with a scripted model. No accounts, API keys or npm install are required to run them from this checkout.

Use a current Node.js release (22 or newer) and run the commands from the repository root. Build [the Wasm module](../../wasm/README.md) once with `sh wasm/build.sh`. A prebuilt `wasm/bloodstream.wasm` also works if it includes `flow_new` and `vad_silero_new`. The older v0.4.0 release predates these exports.

## 1. Make the agent remember an idea

```sh
node examples/wasm/text.mjs
```

[Read the text example](text.mjs). Two calls to `agent.turn()` share one session. The second answer quotes the first idea, “A walking tour of Kyoto”. Try giving each call a new agent and compare the history. Close each agent when done.

## 2. Put a processor before the model

```sh
node examples/wasm/pipeline.mjs
```

[Read the pipeline](pipeline.mjs). The first frame contains only spaces. A processor returns `null` and the model never receives it. The second frame goes through a sample email filter, then `agent.process` produces “For the producer: Questions? Email [email]”. Try adding a processor that counts words after the filter.

## 3. Give the host a recording booth

```sh
node examples/wasm/flow.mjs
node examples/wasm/serve.mjs
```

The first command walks through the graph in Node. The second serves the same agent at [the local recording booth](http://127.0.0.1:8080/examples/wasm/). Press Ctrl-C to stop the server.

1. Choose **Side Streets** or type a show title.
2. Type an opening line or select **Record intro**, allow microphone access, say one short sentence and pause. Silero listens for 800 ms of silence. An incomplete take times out after 20 seconds.
3. For a recording, select **Replay** to hear your own voice. Choose **Retry** to make another take or **Keep** to finish. Nothing is saved to disk.

[The graph and tools](booth.mjs) run through four nodes. Each node declares the tools available to the model. A tool's `next` field changes the active node. The model then sees the tool result and writes the reply.

```text
title  →  intro  →  review  →  done
           ↑           │
           └── retry ──┘
```

[The browser host](browser.mjs) sends short microphone frames to Silero and passes the completed clip to `agent.turn()`. The example's `stt` callback returns the clip duration. To recognize words, replace that callback with a transcription provider. The **Replay** button uses the SDK speaker to play the captured PCM. [Audio API guide](../../sdk/AUDIO.md).

## 4. Cancel a slow provider

```sh
node examples/wasm/interrupt.mjs
```

[Read the interruption example](interrupt.mjs). The host interrupts “Train stations” before the response arrives. Only “Night markets” appears in the final show notes. Pass the supplied signal to `fetch` or another cancellable provider. Interrupting a turn discards pending history, but cannot undo side effects a tool already performed.

## Connect real speech providers

For a separate TypeScript integration, [voice.ts](voice.ts) connects a microphone, Silero, transcription, chat, synthesis and speaker playback. Start the [provider gateway](../../docs/providers.md#sdk-gateway) and use its local access code. See [SDK examples](../../sdk/README.md#connect-live-speech-providers) for provider selection and live Deepgram transcripts. Unlike the local walkthroughs, this sends audio and text to your server and may incur provider charges.

## Test the browser example

With [the Chromium test dependencies](../../wasm/README.md) installed, run `node examples/wasm/check.mjs`. The smoke test supplies a synthetic vowel and checks text input, retry, detection, microphone cleanup, replay, completion and reset.
