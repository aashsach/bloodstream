// A processor receives one frame and returns its replacement or null.
// Put your filters before agent.process so the model sees the cleaned text.
import { readFile } from "node:fs/promises";
import { Agent, Pipeline, loadWasm } from "../../sdk/index.js";

const runtime = await loadWasm(await readFile(new URL("../../wasm/bloodstream.wasm", import.meta.url)));
const agent = new Agent(runtime, {
  instructions: "Repeat the message for the show's producer.",
  async model({ history }) { return `For the producer: ${history.at(-1).content}`; }
});

const pipeline = new Pipeline([
  frame => ({ ...frame, text: frame.text.trim().replace(/\s+/g, " ") }),
  frame => frame.text ? frame : null,
  // Illustrative filter for the sample input, not a privacy guarantee.
  async frame => ({ ...frame, text: frame.text.replace(/\S+@\S+/g, "[email]") }),
  agent.process
]);

try {
  for (const text of ["   ", " Questions?   Email studio@example.org "]) {
    const result = await pipeline.run({ type: "text", text });
    console.log(result?.text ?? "(empty frame dropped)");
  }
} finally {
  agent.close();
}
