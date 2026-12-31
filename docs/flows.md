# Flow Manager

A flow gives each conversation a current node. That node determines the prompt and the set of tools the model may request. Your handler validates arguments and chooses what happens next.

## Try a conversation

Run the [booking example](../app/booking/booking.blood) offline. Each command starts a fresh session. Each argument is one user turn.

```sh
./bloodstream flow-demo morning yes
./bloodstream flow-demo afternoon no
./bloodstream flow-demo early afternoon maybe yes
```

```mermaid
stateDiagram-v2
    [*] --> choose
    choose --> confirm: choose_slot
    confirm --> booked: confirm_booking(true)
    confirm --> cancelled: confirm_booking(false)
    booked --> [*]
    cancelled --> [*]
```

The example records a selection in memory. No calendar or external booking service is involved.

With `OPENAI_API_KEY` exported, try the same graph with the Chat Completions adapter. These commands send data to the configured providers and can incur charges.

```sh
./bloodstream flow-openai "I'd like a morning appointment" "Yes, please"
./bloodstream local-flow
```

The second command records up to six three-second turns on macOS. Wait for each recording prompt. It uses the [configured recognizer and synthesizer](providers.md) and plays the reply before recording again. It runs a separate, half-duplex conversation. The streaming and Realtime modes continue to use their existing pipelines.

## Use the Blood API

Provide an implementation of each of two services. The [scripted model and handlers](../app/booking/booking.blood) are a runnable example.

```blood
provide { booking.Script, booking.Handlers } {
    let session = flows.start(booking.graph())?
    assert session.turn("morning")? == "Confirm the morning appointment?"
    assert session.node() == "confirm"
    assert session.value("slot") == .Some("morning")
    assert session.turn("yes")? == "Morning appointment booked."
    assert session.finished()
}
```

1. Define a `flows.Graph` with an initial node name and a list of `flows.Node` values. Give each node a prompt and its own `flows.Tool` list. Tool parameters are JSON Schema objects encoded as strings. The manager checks object syntax. Handlers must still check argument types, allowed values and permissions.
2. Implement `flows.Model.complete` to return `.Text` or `.Invoke`. The model sees a prompt, message history and the currently allowed tools. The [OpenAI adapter](../app/services/openai/flow.blood) requests one tool at a time and pairs the result with the original call ID.
3. Implement `flows.Handlers.invoke` to return a `flows.Result`. Return model-visible `content`, the updated string map in `state`, and optionally `next: .Some("node")`. Omit `next` to stay on the current node. The manager never automatically copies the state map into the prompt. Keep sensitive values out of tool results.
4. Implement `flows.Handlers.action` to run named lifecycle actions. A transition runs the old node's `post` actions, changes the context, then runs the destination's `pre` actions. Each receives the previous action's state. Use `session.transition("node")?` to route directly from application code.

## Session lifetime

Create one manager per conversation and process turns sequentially. Pass an optional initial state map as the second argument to `flows.start`. The initial node's pre-actions run once at startup.

| Operation or option | Behavior |
| --- | --- |
| `greet()?` | Generate an assistant message when history is empty. |
| `turn(text)?` | Append one user message, handle calls and return the final assistant text. |
| `voice(clip)?` | Transcribe a PCM clip, run a turn and synthesize the response. The caller owns playback. |
| `context: .Append` | Keep prior messages and replace the node prompt and tools. This is the default. |
| `context: .Reset` | Drop all prior messages, including the triggering call and result. Keep session state. |
| `wait_for_user: true` | Withhold tools during the node's opening reply until a user turn arrives. This enforces turn ordering. A sensitive operation still needs application-level authorization. |
| `terminal: true` | Generate a final text reply, run post-actions and end. Terminal nodes cannot expose tools. |
| `close()?` | End early and run post-actions once. Repeated closes are safe. |

A turn permits eight calls by default. Set `max_calls` from 1 to 64. Unknown tools, malformed arguments, repeated call IDs within a turn, failed actions and model errors discard the pending turn. A voice turn also discards pending changes if synthesis fails. The manager cannot undo external writes or playback. Make handlers idempotent before retrying requests. History grows until reset or session disposal, so plan context resets for long conversations.

## Verify changes

Run `blood check`, `blood test`, `blood build --release`, then `python3 examples/check_flows.py`. The HTTP fixture uses loopback and a dummy credential. See the [manager tests](../core/flows/manager_tests.blood) for lifecycle ordering and rollback cases.
