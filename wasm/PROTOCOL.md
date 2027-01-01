# Configurable Wasm agents

For browser and Node applications use the [JavaScript SDK](../sdk/). This page describes the lower-level ABI for hosts that need to implement their own event loop. [generic-check.mjs](generic-check.mjs) is a working host with no provider dependencies.

Wasm runs the [flow manager](../core/flows/) and [agent scheduler](../core/runtime/agent.blood). The host transcribes input, calls the model, executes tools and synthesizes speech. There are no Wasm imports and no provider credentials in the graph. The separate `agent_*` functions still run the scripted booking demo.

## Create a session

Pass a UTF-8 JSON graph to `flow_new(ptr, bytes)`. The return value is a nonzero 64-bit handle or zero on failure. Here is a two-node graph. The first node lets the model request a train lookup. The second asks the model to confirm the result and ends the conversation.

```json
{
  "initial": "search",
  "max_calls": 4,
  "max_history": 32,
  "nodes": [
    {
      "name": "search",
      "prompt": "Ask which train to look up.",
      "tools": [{
        "name": "lookup",
        "description": "Look up a train by number",
        "parameters": "{\"type\":\"object\",\"properties\":{\"number\":{\"type\":\"string\"}}}"
      }],
      "terminal": false,
      "wait_for_user": false,
      "reset": false
    },
    {
      "name": "confirm",
      "prompt": "Tell the passenger the departure time.",
      "tools": [],
      "terminal": true,
      "wait_for_user": false,
      "reset": false
    }
  ]
}
```

- Use distinct names for nodes and for tools within a node. Terminal nodes cannot have tools.
- On transition, `reset` clears history including the current turn's earlier messages. `wait_for_user` withholds tools for the remainder of the turn that entered the node.
- `max_calls` limits tool calls per turn to 1–64. `max_history` limits retained entries to 2–4,096. A tool call and its result use two entries. Older turns are evicted whole. A single turn that exceeds the limit fails.
- Tool parameters and arguments are JSON objects encoded as strings. Wasm checks object syntax, tool availability and call IDs. The host must validate argument values against its schema and authorize side effects.

## Drive a turn

1. Call `flow_begin(handle, ptr, bytes)` with a nonempty UTF-8 transcript of at most 4,096 bytes. The generation is a nonzero 64-bit value. Zero indicates invalid input, an active turn, a finished conversation or a stale handle.
2. Call `flow_poll(handle, generation, outPtr, capacity)`. A positive return value gives the UTF-8 JSON length. On −2 retry with a larger buffer. On −1 the session or generation is invalid. Polling again returns the same task until the host resumes or interrupts it.
3. Run the requested callback. Call `flow_resume(handle, generation, task, ptr, bytes)` with its UTF-8 JSON response. Pass the numeric task from the event as a 64-bit integer. A return value of 1 acknowledges the response. Poll for the next task unless you just committed.
4. On cancellation or any failure, including a zero return from resume, call `flow_interrupt(handle, generation)` and discard the pending work. This returns 1 if it cancelled an active turn. Late generations and duplicate task IDs cannot advance the flow.
5. Reuse the session for subsequent turns. Call `flow_drop(handle)` on disposal, even after a terminal reply. It returns 1 when released and 0 for stale handles.

Every event has `kind`, `node` and `task`. The following exchange follows the example graph.

| Event | Additional fields | Host response |
| --- | --- | --- |
| `model` | `prompt`, `history`, `tools` | `{"kind":"call","id":"t1","name":"lookup","arguments":"{\"number\":\"7\"}"}` |
| `tool` | `id`, `name`, `arguments` | `{"kind":"result","content":"10:15","next":"confirm"}` |
| `model` | Updated prompt, history and tools | `{"kind":"text","text":"Your train departs at 10:15."}` |
| `speech` | `reply`, `finished` | `{"kind":"commit"}` |

Model history entries have `role`, `content`, `call_id` and a nullable `call` with `id`, `name` and `arguments`. A model can answer directly with text. Tool IDs must be unique within a turn. A tool result may use an empty `next` to stay on the current node.

The speech event previews the destination and whether the conversation will end. Commit after synthesis succeeds, or immediately for text-only applications. Until commit, interruption discards all pending history and transitions. External tool side effects cannot be undone by Wasm.

## Memory and limits

Graph and resume payloads each accept up to 65,536 bytes. Events can be larger because they include history. Allocate scratch space with `blood_alloc(bytes, 16)`, check for zero, and free with `blood_free(ptr, bytes)`. Each pointer is a byte offset in the module memory. Recreate typed views after calls that may grow memory. In JavaScript use BigInt for handles, generations and resume task IDs. Keep them paired with their originating instance and session.
