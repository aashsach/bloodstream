// Browser voice assistant. Supply the local gateway access code at runtime.
import {
  Agent, Pipeline, ProviderGateway, SileroVAD, Speaker, startMicrophone,
  type Runtime, type SpeechProviders
} from "../../sdk/index.js";

export function supportAgent(runtime: Runtime, token: string, providers: SpeechProviders = {}) {
  const gateway = new ProviderGateway(runtime, {token});
  return new Agent(runtime, {
    instructions: "Help visitors find a book. Ask one short question at a time.",
    ...gateway.providers(providers)
  });
}

// Call from a click handler. Call the returned stop function on hangup.
export async function startVoice(runtime: Runtime, token: string, onError: (error: unknown) => void, providers: SpeechProviders = {}) {
  const agent = supportAgent(runtime, token, providers);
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
