# Turn telemetry

Request JSON lines on stderr from the streaming pipeline with `BLOODSTREAM_JSON_LOGS=1`. Each completed turn emits one summary when playback has drained.

```sh
BLOODSTREAM_JSON_LOGS=1 ./bloodstream stream-mock
```

```json
{"turn":1,"stt_ms":3,"first_token_ms":6,"first_audio_ms":10,"total_ms":251,"pcm_bytes":11520,"interrupted":0,"session_id":3,"generation":2,"active_tasks":0,"peak_tasks":2,"cancelled_tasks":1,"stale_events":0,"tool_calls":0}
```

Times are elapsed milliseconds from submission. For streaming chat, `first_token_ms` measures the first text delta. For a Flow, it measures the final model text after any tool calls. First audio is timed when the transport schedules its first chunk. The direct Realtime speech and transcript modes use a separate protocol and do not emit this record.

The [agent runtime](runtime.md) also includes these fields in the WebSocket metrics event on the opt-in event routes.

| Field | Meaning |
| --- | --- |
| `session_id`, `generation` | Process-local session and turn attempt. Abandoned attempts advance the generation without advancing the completed turn count. |
| `active_tasks`, `peak_tasks` | Tasks outstanding at completion and the maximum concurrently outstanding in this session. |
| `interrupted`, `cancelled_tasks`, `stale_events` | Cumulative session counts of interruptions, cancelled tasks and rejected task results. |
| `tool_calls` | Validated tool invocations for this completed turn. |

## Optional OTLP over HTTP

The Python wrapper sets the JSON flag, copies stderr, inherits stdin and stdout, forwards SIGINT and SIGTERM, and returns the child exit status. Without `--otlp` it uses only the standard library and does not export telemetry. With `--otlp` it loads the [OpenTelemetry Python SDK and HTTP exporters](https://opentelemetry.io/docs/languages/python/exporters/). Start a collector with OTLP HTTP enabled, then run the wrapper and connect a streaming client as usual.

```sh
export OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318
uv run --no-project --with opentelemetry-exporter-otlp-proto-http \
  python ops/telemetry.py --otlp -- ./bloodstream stream-mock
```

The SDK sends spans to `/v1/traces` and metrics to `/v1/metrics`. Use an HTTPS endpoint outside loopback. The default service name is `bloodstream`, configurable through `OTEL_SERVICE_NAME`. The SDK batches exports and flushes on graceful shutdown. The wrapper passes only `turn`, the four duration fields, `pcm_bytes` and `interrupted` to the SDK. Raw stderr remains visible locally, including any private text logged by the child.

* Each `bloodstream.turn` span ends when the wrapper receives the line. Its start is estimated using `total_ms`.
* `bloodstream.turns` counts completed turns and `bloodstream.pcm` counts output bytes.
* `bloodstream.stt`, `bloodstream.first_token`, `bloodstream.first_audio` and `bloodstream.total` are histograms in milliseconds.

## Offline check

The fixture starts a local HTTP collector and decodes the exported protobuf payloads. It also checks the default no-export path, malformed input, field filtering, stderr passthrough and process exit status. With dependencies already cached, use the following command.

```sh
uv run --offline --no-project --with opentelemetry-exporter-otlp-proto-http \
  python -B ops/check_telemetry.py
```
