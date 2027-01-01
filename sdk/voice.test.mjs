// Exercise the TypeScript example against a local fake fetch, including PCM boundaries.
import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { loadWasm, Pipeline, EnergyVAD } from "./index.js";
import { supportAgent } from "../examples/wasm/voice.ts";

test("voice example takes 48 kHz frames through VAD, recognition, chat and synthesis", async t => {
  const runtime = await loadWasm(await readFile(new URL("../wasm/bloodstream.wasm", import.meta.url)));
  const vad = new EnergyVAD(runtime, {silenceMs:20});
  const agent = supportAgent(runtime, "fixture-access-code-123456", {stt:"deepgram",tts:"cartesia"});
  t.after(() => { vad.close(); agent.close(); });
  const paths = [];
  t.mock.method(globalThis, "fetch", async (url, {body, signal, headers}) => {
    const path = new URL(url).pathname;
    assert.equal(headers.Authorization, "Bearer fixture-access-code-123456");
    paths.push(path);
    assert.equal(signal.aborted,false);
    if (path === "/api/transcribe/deepgram") {
      assert.equal(body.byteLength, 4 * 640);
      return new Response("Something about Rome");
    }
    if (path === "/api/chat/openai") {
      assert.equal(JSON.parse(body).history.at(-1).content, "Something about Rome");
      return Response.json({reply:"Fiction or history?"});
    }
    assert.equal(body, "Fiction or history?");
    return new Response(new Int16Array([1,2,-3]).buffer);
  });
  const pipeline = new Pipeline([frame => vad.push(frame), agent.process]);
  const push = sample => pipeline.run({type:"audio",pcm:new Int16Array(960).fill(sample),rate:48000});
  for (let n=0; n<3; n++) assert.equal(await push(1234), null);
  assert.deepEqual(await push(0), {type:"audio", pcm:new Int16Array([1,2,-3]),rate:24000});
  assert.deepEqual(paths,["/api/transcribe/deepgram","/api/chat/openai","/api/speak/cartesia"]);
});
