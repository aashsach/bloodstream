// A browser voice assistant using your own same-origin provider endpoints.
// See sdk/README.md for their request and response formats.
import {
  Agent, Pipeline, SileroVAD, Speaker, startMicrophone,
  type AgentOptions, type Runtime
} from "../../sdk/index.js";

async function post(path: string, body: BodyInit, signal: AbortSignal, type = "application/json") {
  const response = await fetch(path, {
    method: "POST", body, signal, headers: {"Content-Type": type}
  });
  if (!response.ok) throw new Error(path + " returned " + response.status);
  return response;
}

export function supportAgent(runtime: Runtime) {
  const options: AgentOptions = {
    instructions: "Help visitors find a book. Ask one short question at a time.",
    async stt(audio, {signal}) {
      const response = await post("/api/transcribe", audio.pcm.slice().buffer, signal,
        "application/octet-stream");
      return response.text();
    },
    async model(request, {signal}) {
      const response = await post("/api/chat", JSON.stringify(request), signal);
      const {reply} = await response.json();
      if (typeof reply !== "string") throw new Error("Expected a chat reply");
      return reply;
    },
    async tts(text, {signal}) {
      const response = await post("/api/speak", JSON.stringify({text}), signal);
      return {type: "audio", rate: 24000, pcm: new Int16Array(await response.arrayBuffer())};
    }
  };
  return new Agent(runtime, options);
}

// Call from a click handler. Call the returned stop function on hangup.
export async function startVoice(runtime: Runtime, onError: (error: unknown) => void) {
  const agent = supportAgent(runtime);
  const speaker = new Speaker();
  const replies = new Pipeline([
    agent.process,
    async (frame, {signal}) => {
      if (frame.type === "audio") await speaker.play(frame, {signal});
      return null;
    }
  ]);
  const detector = new SileroVAD(runtime, {onStart: () => replies.interrupt()});
  let stopMic: (() => Promise<void>) | undefined;
  async function stop() {
    replies.interrupt();
    detector.close();
    agent.close();
    await Promise.all([stopMic?.(), speaker.close()]);
  }
  try {
    stopMic = await startMicrophone(async frame => {
      const speech = detector.push(frame);
      if (!speech) return;
      try {
        await replies.run(speech);
      } catch (error) {
        if (!(error instanceof DOMException && error.name === "AbortError")) onError(error);
      }
    }, {onError: error => { void stop(); onError(error); }});
    return stop;
  } catch (error) {
    await stop();
    throw error;
  }
}
