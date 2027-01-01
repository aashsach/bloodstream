import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { Agent, Pipeline, loadWasm } from "./index.js";

const runtime = await loadWasm(await readFile(new URL("../wasm/bloodstream.wasm", import.meta.url)));
const audio = {type:"audio", pcm: new Int16Array(320), rate:16000};
function create(t, options) {
  const agent = new Agent(runtime, { instructions: "Help", ...options });
  t.after(() => agent.close());
  return agent;
}

test("multiple agents retain their own UTF-8 history, including large requests", async t => {
  const model = ({history}) => history[0].content;
  const a = create(t,{model});
  const b = create(t,{model});
  const input = "🎤".repeat(1024);
  assert.equal((await a.turn(input)).reply, input);
  assert.equal((await b.turn("hello")).reply, "hello");
  assert.equal((await a.turn("again")).reply, input);
  await assert.rejects(a.turn(input + "!"), /4096/);
  a.close();
  await assert.rejects(a.turn("again"), /closed/);
});

test("model → tool → terminal node with call history and synthesis", async t => {
  let calls = 0;
  const agent = create(t, {
    flow: { initial:"entry", nodes: {
      entry: { instructions:"search", tools:["lookup"] },
      done: { instructions:"answer", terminal:true }
    }},
    tools: { lookup: {
      parameters: { type:"object" },
      execute: async args => {
        assert.deepEqual(args, {id:1});
        calls++;
        return {content:"found", next:"done"};
      }
    }},
    stt: frame => { assert.equal(frame,audio); return "check"; },
    model({node, prompt, history, tools}) {
      if (node === "entry") {
        assert.deepEqual(tools[0].parameters, {type:"object"});
        assert.equal(history[0].content, "check");
        return {name:"lookup", arguments:{id:1}};
      }
      assert.equal(prompt,"Help\nanswer");
      assert.deepEqual(tools,[]);
      assert.deepEqual(history[1].call.arguments,{id:1});
      assert.equal(history[2].callId,history[1].call.id);
      return history.at(-1).content;
    },
    tts: text => {assert.equal(text,"found"); return audio;}
  });
  assert.deepEqual(await agent.turn(audio), {reply:"found",node:"done",finished:true,audio});
  assert.equal(calls,1);
  assert.equal(agent.finished,true);
  await assert.rejects(agent.turn("again"), /finished/);
});

test("failed TTS and invalid tool requests discard drafts and allow retry", async t => {
  let invoked = false;
  const agent = create(t, {
    flow:{initial:"safe",nodes:{safe:{instructions:"no tools"}}},
    tools:{secret:{execute(){ invoked = true; }}},
    model({history}) {
      assert.equal(history.length,1);
      if (history[0].content === "attack") return {name:"secret",arguments:{}};
      return history[0].content;
    },
    tts(text) { if (text === "bad") throw new Error("no voice"); return audio; }
  });
  await assert.rejects(agent.turn("attack"), /rejected/);
  assert.equal(invoked,false);
  await assert.rejects(agent.turn("bad"), /no voice/);
  assert.equal((await agent.turn("good")).reply,"good");
});

test("interruption releases a hung model and stale callbacks cannot commit", async t => {
  const started = Promise.withResolvers();
  const late = Promise.withResolvers();
  const a = create(t, { model({history}, {signal}) {
    if (history.at(-1).content === "wait") { started.resolve(signal); return late.promise; }
    return history.map(m => m.content).join(",");
  }});
  const first = a.turn("wait");
  const signal = await started.promise;
  await assert.rejects(a.turn("overlap"), /busy/);
  assert.equal(a.interrupt(),true);
  assert.ok(signal.aborted);
  const next = a.turn("new");
  late.resolve("discard me");
  await assert.rejects(first,{name:"AbortError"});
  assert.equal((await next).reply, "new");
  assert.equal((await a.turn("again")).reply, "new,new,again");
});

test("pipeline abort during recognition and close during model work", async t => {
  const pending = Promise.withResolvers();
  const a = create(t,{stt:()=>new Promise(()=>{}),model:()=>pending.promise});
  const pipeline = new Pipeline([a.process]);
  const run = pipeline.run(audio);
  pipeline.interrupt();
  await assert.rejects(run,{name:"AbortError"});
  assert.equal(a.busy,false);
  const turn = a.turn("hello");
  await Promise.resolve();
  a.close();
  await assert.rejects(turn,{name:"AbortError"});
  pending.resolve("late");
});

test("invalid graph, malformed audio and missing handlers fail early", async t => {
  assert.throws(()=>create(t,{model:()=>"",flow:{initial:"x",nodes:{}}}),/Invalid flow/);
  assert.throws(()=>create(t,{model:()=>"",tools:{missing:{}}}),/Missing tool/);
  const a = create(t,{model:()=> "ok"});
  await assert.rejects(a.turn(audio), /stt/);
  await assert.rejects(a.turn({...audio,rate:1}), RangeError);
  const pipeline = new Pipeline([a.process]);
  assert.deepEqual(await pipeline.run({type:"text",text:"hello"}),{type:"text",text:"ok"});
});
