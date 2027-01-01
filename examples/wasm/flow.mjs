// Drive the same graph as the browser demo without microphone permissions.
import { readFile } from "node:fs/promises";
import { loadWasm } from "../../sdk/index.js";
import { createBooth } from "./booth.mjs";

const runtime = await loadWasm(await readFile(new URL("../../wasm/bloodstream.wasm", import.meta.url)));
const booth = createBooth(runtime);
try {
  for (const input of [
    "Side Streets",
    "Hello and welcome to the show.",
    "retry",
    "Today we follow a river underneath Tokyo.",
    "keep"
  ]) {
    const { node, reply, finished } = await booth.turn(input);
    console.log(`You: ${input}\n[${node}] ${reply}`);
    if (finished) break;
  }
} finally {
  booth.close();
}
