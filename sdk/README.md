# Bloodstream for JavaScript and TypeScript

Build a text or voice agent in Node or the browser. One Wasm instance can host multiple independent conversations. The SDK has no runtime npm dependencies. It includes TypeScript declarations.

## Try it in the repo

Build from the repository root with Blood 0.0.28 and `wasm-ld`. Use Node 24 or newer for the examples and tests.

```sh
sh wasm/build.sh
node examples/wasm/text.mjs
node examples/wasm/pipeline.mjs
node examples/wasm/flow.mjs
node examples/wasm/interrupt.mjs
node examples/wasm/serve.mjs
```

Open [the recording booth](http://127.0.0.1:8080/examples/wasm/) after the last command. Type a title and an introduction, or record one and pause. The example runs locally and uses a scripted model. Silero detects when you speak. The booth measures take duration without transcribing it.

## Use it in another project

Run `npm --prefix sdk run bundle` in the repo after the Wasm build. Install the generated tarball in your project with `npm install /path/to/sdk/aashsach-bloodstream-0.4.0.tgz`. This local package contains the matching Wasm binary and notices. No registry publication is required.

Save the following as `chat.mjs` in that project and run `node chat.mjs`.

```js
import { readFile } from "node:fs/promises";
import { Agent, loadWasm } from "@aashsach/bloodstream";

const file = new URL(import.meta.resolve("@aashsach/bloodstream/bloodstream.wasm"));
const runtime = await loadWasm(await readFile(file));
const agent = new Agent(runtime, {
  instructions: "Remember the first city the user mentions.",
  model: ({history}) => history.length === 1
    ? "Got it."
    : "You started with " + history[0].content + "."
});
try {
  console.log(await agent.turn("Nairobi"));
  console.log(await agent.turn("Which city did I mention?"));
} finally {
  agent.close();
}
```

In a browser, serve the Wasm file with the app and use `await loadWasm("/bloodstream.wasm")`. The loader also accepts bytes and compiled WebAssembly modules. Serve the SDK as ES modules for the microphone worklet. See [audio and pipelines](AUDIO.md) for device access, buffering, resampling and playback.

## What runs where?

The Wasm runtime validates the graph, tracks conversation history, checks which tools a node may use, schedules each task, and commits completed turns. The JavaScript host runs the async callbacks and composes frame processors. You choose your providers. Model, recognition and speech synthesis services are not bundled.

| Callback | Receives | Returns |
| --- | --- | --- |
| `stt` | Mono audio frame | Transcript string |
| `model` | Current node, prompt, history, available tools | Reply string or `{name, arguments, id?}` |
| `tools[name].execute` | Parsed arguments object | `{content: string, next?: string}` |
| `tts` | Final reply string | Mono audio frame |

Each callback also gets `{signal}` as its second argument. Pass the signal to fetch. Provide `stt` only for audio input and `tts` only when you want synthesized output. A turn resolves to `{node, reply, finished, audio?}`.

## Give the model a tool

This example lets the model look up library hours in one node. The tool chooses the next node. The terminal node has no tools and ends the session after its reply.

```js
const library = new Agent(runtime, {
  flow: {
    initial: "desk",
    nodes: {
      desk: {instructions: "Look up today's hours.", tools: ["hours"]},
      answer: {instructions: "Report the hours.", terminal: true}
    }
  },
  tools: {
    hours: {
      description: "Return today's opening hours",
      execute: () => ({content: "9 am to 5 pm", next: "answer"})
    }
  },
  model: ({node, history}) => node === "desk"
    ? {name: "hours", arguments: {}}
    : "We're open " + history.at(-1).content + "."
});
try {
  console.log(await library.turn("When are you open?"));
} finally {
  library.close();
}
```

Without a graph the agent uses one node named `main` with every registered tool. With a graph, each node must explicitly list its tools. Global instructions, if supplied, precede each node's instructions. A tool result without `next` stays at the current node. The model runs again after each result. Setting `waitForUser` on a destination hides its tools until another user turn. Setting `reset` clears the draft history on entry, including the triggering tool result.

Model history includes assistant calls under `call` and tool results with a matching `callId`. Tool parameters describe the expected JSON object to the model. **Validate arguments and authorization in the handler** before acting. A cancelled turn cannot reverse external changes such as sending an email.

## Compose a pipeline

Each processor receives a text or audio frame and a cancellation context. Return a replacement frame or `null` to stop that run. Use the bound `agent.process` method as a stage. It emits audio when synthesis is enabled and text otherwise.

```js
import { Pipeline } from "@aashsach/bloodstream";

const assistant = new Agent(runtime, {
  instructions: "Repeat the sanitized question.",
  model: ({history}) => history.at(-1).content
});
const pipeline = new Pipeline([
  frame => frame.type === "text"
    ? {type: "text", text: frame.text.replace(/\d/g, "#")}
    : frame,
  assistant.process
]);
try {
  console.log(await pipeline.run({type: "text", text: "Order 123"}));
} finally {
  assistant.close();
}
```

## Connect live speech providers

Start the [local gateway](https://github.com/aashsach/bloodstream/blob/main/docs/providers.md#sdk-gateway) with the relevant provider keys. Pass its access code as `token` in your app. Live requests send audio and text to providers and can incur charges.

```js
import { ProviderGateway } from "@aashsach/bloodstream";

const gateway = new ProviderGateway(runtime, {token});
const agent = new Agent(runtime, {
  instructions: "Help visitors find a book.",
  ...gateway.providers({stt: "deepgram", tts: "cartesia"})
});
```

Use `gateway.providers()` for OpenAI at all three stages. Recognition supports OpenAI and Deepgram. Synthesis supports OpenAI, ElevenLabs and Cartesia. You can also use any returned callback independently. The [TypeScript voice example](https://github.com/aashsach/bloodstream/blob/main/examples/wasm/voice.ts) connects these callbacks to Silero, microphone capture and speaker playback. From a click handler call `const stop = await startVoice(runtime, token, console.error)`. Call `await stop()` on hangup.

For live transcription, open a separate stream and feed each 20 ms microphone frame as it arrives. Replace the on-screen interim text with each update. Append only final results to the permanent transcript. Each event also exposes `speechFinal` and a `words` array with times in seconds and confidence scores.

```js
import { startMicrophone } from "@aashsach/bloodstream";

const live = await gateway.deepgramLive({
  onTranscript: ({text, final}) => console.log(final ? "final" : "interim", text)
});
try {
  const stop = await startMicrophone(frame => live.push(frame), {onError: () => live.close()});
  try {
    await new Promise(resolve => setTimeout(resolve, 5000));
  } finally {
    await stop();
  }
  const transcript = await live.finish();
  if (transcript) console.log(await agent.turn(transcript));
} finally {
  live.close();
  agent.close();
}
```

Passing a transcript to `agent.turn` skips buffered recognition. Live streams accept up to 60 seconds of audio. Pass an AbortSignal to `deepgramLive` or call `close()` to cancel.

## Cancellation and limits

- One turn runs per agent. Call `agent.interrupt()` to cancel a turn before starting another, or pass `{signal}` to `turn`. Late completions are ignored. The voice example interrupts a pending reply or playback on new speech.
- A failed or interrupted turn discards its pending history and node changes. Commit happens after synthesis succeeds, before playback. Already committed turns survive playback interruption.
- Call `close()` when finished. For a new conversation create a fresh agent on the same runtime.
- The default budgets are 8 tool calls per turn and 132 history entries. Set `maxCalls` (1–64) and `maxHistory` (2–4096) at construction. History trims whole prior turns. A single turn must fit its budget.
- Transcripts allow 4,096 UTF-8 bytes. Serialized graph and callback responses allow 65,536 bytes each. The SDK reads model requests up to 16 MiB. Audio uses mono signed PCM16 at 8–48 kHz.
