// A new speaker interrupts a slow response. Pass the SDK's AbortSignal to
// the provider so the underlying work also stops.
import { readFile } from "node:fs/promises";
import { setTimeout as delay } from "node:timers/promises";
import { Agent, loadWasm } from "../../sdk/index.js";

const runtime = await loadWasm(await readFile(new URL("../../wasm/bloodstream.wasm", import.meta.url)));
const agent = new Agent(runtime, {
  instructions: "List the topics in the show notes.",
  async model({ history }, { signal }) {
    await delay(200, undefined, { signal });
    return history.filter(entry => entry.role === "user").map(entry => entry.content).join(", ");
  }
});

try {
  const pending = agent.turn("Train stations");
  await delay(20);
  agent.interrupt();
  try {
    await pending;
  } catch (error) {
    if (error.name !== "AbortError") throw error;
    console.log("First turn interrupted.");
  }
  // The discarded topic never reached committed conversation history.
  console.log("Show notes:", (await agent.turn("Night markets")).reply);
} finally {
  agent.close();
}
