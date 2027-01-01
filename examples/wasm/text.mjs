// Run with Node. The bytes come from disk, so no web server is needed.
import { readFile } from "node:fs/promises";
import { Agent, loadWasm } from "../../sdk/index.js";

const runtime = await loadWasm(await readFile(new URL("../../wasm/bloodstream.wasm", import.meta.url)));
const agent = new Agent(runtime, {
  instructions: "Remember the first idea for the podcast.",
  // A deterministic callback makes history easy to inspect. To use a live
  // model, send the request to your own authenticated backend here.
  async model({ history }) {
    const ideas = history.filter(entry => entry.role === "user");
    return ideas.length === 1 ? "Got it!" : `Your first idea was “${ideas[0].content}”.`;
  }
});

try {
  for (const text of ["A walking tour of Kyoto", "What was my first idea?"]) {
    console.log("You:", text);
    console.log("Agent:", (await agent.turn(text)).reply);
  }
} finally {
  agent.close();
}
