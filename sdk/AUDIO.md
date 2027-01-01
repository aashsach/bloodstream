# Audio pipelines

`Pipeline.run(frame)` sends a single frame through an ordered array of functions. Each function receives the previous result and `{ signal }`. It can return a new frame, return `null` to stop the run, or resolve a promise to either result. A thrown error rejects the run.

Audio frames carry mono PCM16 in an `Int16Array` and a sample rate in Hz. Text frames carry a string. In this example, Wasm converts 20 ms of audio from 48 kHz to 16 kHz. The second stage reports the new sample count.

```js
import { Pipeline, loadWasm, resample } from "./index.js";

const runtime = await loadWasm("/wasm/bloodstream.wasm");
const pipeline = new Pipeline([
  audio => resample(runtime, audio, 16000),
  audio => ({ type: "text", text: audio.pcm.length + " samples" })
]);

const result = await pipeline.run({
  type: "audio", rate: 48000, pcm: new Int16Array(960)
});
console.log(result.text); // 320 samples
```

In Node, pass file bytes from `readFile` to `loadWasm`. The resampler accepts individual clips from 8 to 48 kHz, up to 60 seconds. The returned samples are owned by JavaScript and survive Wasm memory growth.

## Detect a spoken phrase in the browser

Serve the SDK as ES modules over HTTPS or localhost. The microphone opens an AudioWorklet from the same URL as `pipeline.js`. Keep that file separately loadable if your application uses a bundler. Only start capture from a user gesture and tell the user where audio goes.

This example uses the runtime above and two buttons with IDs `listen` and `stop`. Detection runs locally.

```js
import { SileroVAD, startMicrophone } from "./index.js";

const listen = document.querySelector("#listen");
const stop = document.querySelector("#stop");

listen.onclick = async () => {
  listen.disabled = true;
  const controller = new AbortController();
  const vad = new SileroVAD(runtime, {
    threshold: 0.5,
    silenceMs: 500,
    onStart: () => console.log("Speech started")
  });
  function finish() {
    controller.abort();
    vad.close();
    listen.disabled = false;
  }
  stop.onclick = finish;
  try {
    await startMicrophone(frame => {
      const speech = vad.push(frame);
      if (!speech) return;
      console.log("Phrase length in seconds", speech.pcm.length / speech.rate);
    }, {
      signal: controller.signal,
      onError(error) { finish(); console.error(error); }
    });
  } catch (error) {
    if (!controller.signal.aborted) { finish(); console.error(error); }
  }
};
```

- `startMicrophone` requests a mono track with echo cancellation and noise suppression. Its callback receives one 20 ms frame at a time. The returned stop function releases the tracks and closes the context. An abort signal also stops capture.
- `SileroVAD` accepts a probability threshold from 0.001 to 1, rounded to thousandths. `EnergyVAD` uses RMS amplitude from 1 to 32768 and defaults to 600. Both accept an integer `silenceMs` from 1 to 10000, rounded up to the next 20 ms frame.
- `push` requires exactly 20 ms of samples. It returns `null` until a phrase ends or reaches the segment limit. Each returned clip is 16 kHz and includes up to 200 ms of pre-roll at onset and any ending silence. Continuous speech is split into clips of at most 60 seconds. `onStart` fires once for the continuous phrase.
- Call `reset()` to discard partial speech and the model's context. Call `close()` when done. Use a separate detector per microphone.

## Connect an agent and interrupt playback

Given an agent with speech recognition and synthesis callbacks, create a speaker from a user gesture, then use `agent.process` as a pipeline stage.

```js
import { Speaker } from "./index.js";

const speaker = new Speaker();
const replies = new Pipeline([
  agent.process,
  async (frame, { signal }) => {
    if (frame.type === "audio") await speaker.play(frame, { signal });
    return null;
  }
]);

const detector = new SileroVAD(runtime, { onStart: () => replies.interrupt() });
const stopMic = await startMicrophone(async frame => {
  const speech = detector.push(frame);
  if (!speech) return;
  try {
    await replies.run(speech);
  } catch (error) {
    if (error.name !== "AbortError") console.error(error);
  }
});

async function hangUp() {
  replies.interrupt();
  await stopMic();
  detector.close();
  agent.close();
  await speaker.close();
}
```

Microphone callbacks can overlap so an ongoing reply can be interrupted. Keep detection synchronous. Serialize complete clips if you need to process long continuous speech with a single agent. `interrupt()` cancels every active run, and `run(frame, { signal })` lets you cancel just one. Pass the signal into your own fetch calls and other long-running stages. Cancellation drops late results but cannot undo an external action already taken.

A new `speaker.play` interrupts any previous clip. Manual interruption rejects the playback promise with `AbortError`. A caller-provided abort signal rejects with its reason.
