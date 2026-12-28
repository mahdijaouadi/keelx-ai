# Observability

Every finished session's record holds its `totals`, returned by both sessions routes:

| Total | From |
|---|---|
| `duration_seconds` | start to end |
| `input_tokens`, `output_tokens`, `cache_write_tokens`, `cache_read_tokens` | the keelx transcript's usage |
| `turns` | assistant turns in the keelx transcript |
| `tool_calls` | tool calls in the keelx transcript |
| `skills` | skills the session loaded, each once |
| `trades` | orders created in the Trader's Alpaca account while the session ran; `null` if Alpaca could not be reached |

`totals` is `null` until the session finishes, and for a session cut off by a server stop.

## Telemetry with the otel-lgtm stack

```sh
docker compose up -d     # Grafana's otel-lgtm stack; GRAFANA_PORT=3001 if 3000 is taken
KEELX_TELEMETRY_ENDPOINT=http://127.0.0.1:4318 uv run keelx
```

Grafana is at http://127.0.0.1:3000 (admin/admin), or on `GRAFANA_PORT` if you set it.

keelx sends **no metrics**, and has Claude Code send none either: a session's numbers are on its trace. Telemetry is:

- **Traces (Tempo).** A Wake is a `keelx.wake` span, from when its oldest Nudge or Firing arrived to the end of its session, around a `keelx.session` span for the run; the Wake span carries `nudges` and `firings`. A Dream is a `keelx.session` span alone. Claude Code's own spans (`claude_code.interaction`, `claude_code.llm_request`, `claude_code.tool`, beta) join the same trace under `keelx.session`.
- **Events (Loki).** Claude Code's events: prompts, API requests (with tokens and cost), tool decisions and results.

Every span and event carries `trader_id` and `session_id` (Claude Code's also as resource attributes), so `{ span.session_id = "<session id>" }` finds keelx's and Claude Code's spans alike. Each `keelx.session` span also carries `kind` (`wake` or `dream`), `outcome`, and the session totals as attributes: `input_tokens`, `output_tokens`, `cache_write_tokens`, `cache_read_tokens`, `turns`, `tool_calls`, `skills`, and `trades` when the Broker could tell. A session's duration is its span's duration. A failed or timed-out session's span has error status.

Find sessions in Tempo with TraceQL:

| Question | TraceQL |
|---|---|
| One session | `{ span.session_id = "<session id>" }` |
| One Trader's sessions | `{ name = "keelx.session" && span.trader_id = "swing" }` |
| Dreams only | `{ name = "keelx.session" && span.kind = "dream" }` |
| Failed sessions | `{ name = "keelx.session" && status = error }` |
| Sessions above a token threshold | `{ name = "keelx.session" && span.input_tokens > 100000 }` |
| Sessions that ran over 10 minutes | `{ name = "keelx.session" && duration > 10m }` |
