# Flow Manager

A flow gives each conversation a current node. That node determines the prompt and the set of tools the model may request. Your handler validates arguments and chooses what happens next.

## Try a conversation

Run the [booking example](../core/booking/booking.blood) offline. Each command starts a fresh session. Each argument is one user turn.

```sh
./bloodstream flow-demo morning yes
./bloodstream flow-demo afternoon no
./bloodstream flow-demo morning "actually afternoon" yes
```

```mermaid
stateDiagram-v2
    [*] --> choose
    choose --> confirm: choose_slot
    confirm --> confirm: revised slot
    confirm --> booked: confirm_booking(true)
    confirm --> cancelled: confirm_booking(false)
    booked --> [*]
    cancelled --> [*]
```

The example only records a selection in memory. Try the correction in the third command. You should get a new question about the afternoon before the demo can book it. The booking handler checks the caller’s latest words against the requested action. It accepts a small set of explicit answers such as “yes”, “yes please”, “no” and “cancel”. A “yes” requires the previous committed reply to name the selected slot. This English-language demo does not authorize external calendar writes.

With `OPENAI_API_KEY` exported, try the same graph with the Chat Completions adapter. These commands send data to the configured providers and can incur charges.

```sh
./bloodstream flow-openai "I'd like a morning appointment" "Yes, please"
./bloodstream local-flow
```

The first command uses only the chat service. The second records up to six three-second turns on macOS. Wait for each recording prompt. It uses the [configured recognizer and synthesizer](providers.md) and plays the reply before recording again.

## Streaming conversations

Use `--booking` to make the booking flow the default for a streaming process. The first two commands are offline demos. The last two use live providers and can incur charges.

```sh
./bloodstream stream-mock --serve --booking
./bloodstream local-mock --booking
./bloodstream stream-openai --serve --booking --vad
./bloodstream local-openai --booking
```

For a server hosting both ordinary chat and booking sessions, start `./bloodstream stream-mock --serve` without the flag. Select a route when connecting. Each connection owns its own history, slot selection and pending work.

| WebSocket path | Default behavior without `--booking` |
| --- | --- |
| `/` | Ordinary chat with audio and control frames |
| `/events` | Ordinary chat plus transcript, assistant and timing events |
| `/booking` | Booking with audio and control frames |
| `/booking/events` | Booking plus text and timing events |

Follow the [WebSocket protocol](websocket.md) for framing, authentication and `--vad`. In manual mode submit audio followed by `turn_end`, wait for `turn_done`, then repeat on the same connection. Event paths expose transcript text. In mock booking sessions the recognizer simulates “morning” and then “yes” across two separate voice turns, and the synthesizer returns tones. Use `flow-demo` to test different text.

The live booking path polls recognition, a nonblocking Chat Completions request and streaming PCM synthesis. OpenAI streaming transcription uses server-sent events. Each model step waits for one complete text or tool reply before acting, so it cannot start synthesis from the first token. The runtime commits the draft after playback drains. For a WebSocket this is server-side pacing and output delivery, without a client speaker acknowledgement. Interrupting a pending reply discards its draft. Clients must clear queued audio on `interrupted`. The separate [Realtime speech-to-speech path](realtime.md) does not accept `--booking`.

## Use the Blood API

Provide an implementation of each of two services. The [scripted model and handlers](../core/booking/booking.blood) are a runnable example.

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

A turn permits eight calls by default. Set `max_calls` from 1 to 64. Unknown tools, malformed arguments, repeated call IDs within a turn, failed actions and model errors discard the pending turn. A voice turn also discards pending changes if synthesis fails. The manager cannot undo external writes or playback. Make handlers idempotent before retrying requests. Set `Graph.max_history` to limit the message count to 2–4,096 entries. The default is 132. Older turns leave history as a unit so a tool result stays with its call. If the active turn alone exceeds the budget, the turn fails. Set a separate limit on individual payload sizes and model tokens where needed.

## Drive a turn asynchronously

The [pending turn API](../core/flows/pending.blood) keeps the graph and committed history on the manager. Use distinct numeric session IDs as the third argument to `flows.start` when sharing a dispatcher across sessions. Keep one pending turn per session.

1. Call `flows.begin(manager, text)?` to create a draft. Use `pending.request(manager)?` to build the next model request.
2. For an immediate handler, call `pending.resume(manager, reply)?`. A result of `.None` means another model request is needed. A result of `.Some(text)` is ready to speak.
3. For a deferred tool, use `pending.dispatch(manager, call)?` instead of resuming the invocation. Send the returned node, validated call and state to a worker. Complete it with `pending.resolve_tool(manager, call_id, move result)?` before requesting another model step. One call can be outstanding. Dispatch supplies the current transcript and last committed reply in `Call.user_text` and `Call.previous_reply`, overriding any model-supplied values.
4. Call `manager.commit(move pending)?` once the response has drained. On interruption or error, cancel outstanding work and drop the pending turn. Group completions by session and turn generation so a late result cannot reach a later turn that reuses a call ID.

The manager rejects stale revisions and mismatched session IDs. A dropped turn leaves committed state intact. Lifecycle actions and immediate handlers run inline, so keep them short. Use deferred tools for network work. The synchronous methods use the same transitions and return only after their model calls complete.

## Verify changes

Run `blood check`, `blood test`, `blood build --release`, then `python3 examples/check_flows.py`. The HTTP fixture uses loopback and a dummy credential. See the [manager tests](../core/flows/manager_tests.blood) for lifecycle ordering and rollback cases.
