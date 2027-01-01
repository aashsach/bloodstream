// Explicitly opt in to two billed synthesis requests and two recognition requests.
// No recordings or provider keys are required in this process.
import { readFile } from "node:fs/promises";
import { setTimeout as delay } from "node:timers/promises";
import { loadWasm, ProviderGateway, resample } from "../../sdk/index.js";

if (process.argv[2] !== "--live" || !process.env.BLOODSTREAM_TOKEN) {
  console.error("Start the gateway with all three keys, set BLOODSTREAM_TOKEN and pass --live. Provider charges apply.");
  process.exit(2);
}
const runtime = await loadWasm(await readFile(new URL("../../wasm/bloodstream.wasm", import.meta.url)));
const gateway = new ProviderGateway(runtime, { token: process.env.BLOODSTREAM_TOKEN, url: process.env.BLOODSTREAM_GATEWAY_URL });
const context = { signal: AbortSignal.timeout(180000) };
const phrase = "Today we are reading a book about the ocean.";
const verify = text => {
  if (!/\bocean\b/i.test(text)) throw new Error("Expected the word ocean in the transcript");
};

const {tts, stt} = gateway.providers({tts: "elevenlabs", stt: "deepgram"});
const clip = await tts(phrase, context);
verify(await stt(clip, context));
console.log("ElevenLabs → Deepgram HTTP passed");

const voice = gateway.providers({tts: "cartesia"});
const audio = resample(runtime, await voice.tts(phrase, context), 16000);
const stream = await gateway.deepgramLive({
  ...context,
  onTranscript: event => console.log(event.final ? "final" : "interim", event.text)
});
try {
  for (let offset = 0; offset < audio.pcm.length; offset += 320) {
    const pcm = new Int16Array(320);
    pcm.set(audio.pcm.subarray(offset, offset + 320));
    stream.push({type: "audio", rate: 16000, pcm});
    await delay(20);
  }
  verify(await stream.finish());
  console.log("Cartesia → Deepgram WebSocket passed");
} finally {
  stream.close();
}
