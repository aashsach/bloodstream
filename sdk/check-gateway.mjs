// Run via bridges.test_gateway, which provides local upstream fixtures.
import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import {Agent,ProviderGateway,loadWasm} from "./index.js";
const rt = await loadWasm(await readFile("wasm/bloodstream.wasm"));
const gateway = new ProviderGateway(rt, {token:process.env.BLOODSTREAM_TOKEN,url:process.env.BLOODSTREAM_GATEWAY_URL});
const frame = {type:"audio",rate:48000,pcm:new Int16Array(960).fill(100)};
const agent = new Agent(rt, {
  ...gateway.providers({stt:"deepgram",tts:"cartesia"}),
  instructions:"Find books",
  tools:{find:{execute({title}){assert.equal(title,"Dune");return {content:"shelf 2"};}}}
});
const result = await agent.turn(frame);
assert.equal(result.reply,"On shelf 2");
assert.deepEqual([...result.audio.pcm],[1,2]);
agent.close();
const ctx = {signal:new AbortController().signal};
assert.equal(await gateway.providers().stt(frame,ctx),"hello");
for (const tts of ["openai","elevenlabs"]) {
  const audio = await gateway.providers({tts}).tts("Hi",ctx);
  assert.deepEqual([...audio.pcm],[1,2]);
}
const messages = [];
const interim = Promise.withResolvers();
const live = await gateway.deepgramLive({onTranscript:event=>{messages.push(event);interim.resolve();}});
live.push(frame);
await interim.promise;
assert.equal(messages[0].text,"hel");
assert.equal(messages[0].final,false);
assert.equal(await live.finish(),"hello");
assert.equal(messages[1].speechFinal,true);
assert.equal(messages[1].words[0].word,"hello");
const controller = new AbortController();
const cancelled = await gateway.deepgramLive({signal:controller.signal});
controller.abort();
await assert.rejects(cancelled.done, {name:"AbortError"});
