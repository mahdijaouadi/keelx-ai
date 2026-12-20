# keelx-ai
KeelX — a swing-trading portfolio-manager agent built on Claude Code and Alpaca, with deterministic risk controls. Paper trading only.

## Running keelx

keelx is a Python 3.12 project managed with [uv](https://docs.astral.sh/uv/). Start it yourself, on any OS:

```sh
uv sync
uv run uvicorn keelx.app:app     # or: uv run keelx
```

The machine also needs the `claude` command (installed and logged in), which runs each session, and `uvx`, which runs each session's Alpaca MCP server on the Trader's paper account.

Code layout (hexagonal):

- `domain/`: the Trader, Alarms and Firings, Nudges, Sessions, the keelx transcript format and the ports (interfaces) the core needs.
- `services/`: the application services, behind every inbound adapter.
- `adapters/inbound/`: what drives the core (the FastAPI web API and each Trader's Alarm MCP endpoint).
- `adapters/outbound/`: what the core drives, one implementation per port (SQLite Store, secrets files, system clock, Claude Code Harness, Alpaca Broker).
- `config/`: settings, the single-worker guard and the Trader folder template.

keelx refuses to start with more than one worker (`--workers` or `WEB_CONCURRENCY`): a second worker would fire every Alarm twice.

Settings come from environment variables:

| Variable | Default | |
| --- | --- | --- |
| `KEELX_DATA_DIR` | `~/.keelx` | Holds `traders/<id>/`, `secrets/`, `logs/`, `backups/` and the database |
| `KEELX_DATABASE_URL` | `sqlite:///<data dir>/keelx.db` | |
| `KEELX_TELEMETRY_ENDPOINT` | unset | OTLP/HTTP endpoint for traces and metrics, such as `http://127.0.0.1:4318`; unset sends none |
| `KEELX_MAX_CONCURRENT_SESSIONS` | `2` | Sessions running at once, across all Traders |
| `KEELX_BIND_ADDRESS` | `127.0.0.1` | Used by `uv run keelx`; with plain `uvicorn`, pass `--host` too |
| `KEELX_PORT` | `8000` | Used by `uv run keelx`; with plain `uvicorn`, pass the same `--port` |

v1 has no authentication: keep the bind address on localhost. Sessions reach their Alarm MCP endpoint at `http://<bind address>:<port>` (loopback for `0.0.0.0`), so when you start plain `uvicorn` with another `--host` or `--port`, set `KEELX_BIND_ADDRESS` and `KEELX_PORT` to match.

### Creating a Trader

```sh
curl -X POST localhost:8000/traders -H 'content-type: application/json' \
  -d '{"id": "swing", "alpaca_api_key": "PK...", "alpaca_secret_key": "..."}'
```

This builds `traders/swing/` from the template (`trader.toml`, `persona.md`, `notes.md`, `salient.md`, `wiki/index.md`, `dream.md`) and stores the Alpaca keys under `secrets/`, outside the Trader's folder. Edit the persona and settings as files. `GET /traders` and `GET /traders/{id}` never return credentials.

### Nudging a Trader and reading its reply

```sh
curl -X POST localhost:8000/traders/swing/nudges -H 'content-type: application/json' \
  -d '{"message": "How is the market looking?"}'      # 202 {"id": "<nudge id>"}
curl localhost:8000/traders/swing/sessions           # the Trader's sessions, oldest first
curl localhost:8000/sessions/<session id>            # status, outcome, final_reply, error, nudge_ids, totals
```

A Nudge wakes the Trader in a session of the `claude` command (installed and logged in on the same machine), run headless in the Trader's folder. A Trader runs one session at a time: Nudges sent during a session are delivered together in its next Wake. A session that fails or runs past `session_timeout_minutes` (in `trader.toml`) drops its batch, without retry; the failure is recorded on the session. Each session's transcript is kept twice, under `logs/<trader id>/sessions/<session id>/`: `raw.log` (the harness's own output) and `transcript.json` (the harness-independent keelx transcript).

### Alarms

A Trader schedules its own Wakes with time and price Alarms. keelx serves each Trader a Streamable HTTP MCP endpoint at `/traders/<id>/mcp`, and each session is configured with its own Trader's endpoint only. Its tools: `set_time_alarm` (exact date and time with a timezone offset, optional note), `set_price_alarm` (symbol, level, direction `up` or `down`, optional note), `list_alarms` and `cancel_alarm`. The endpoint only answers requests addressed to a loopback host or keelx's bind address.

The Scheduler fires each Alarm once, at its exact time, as a Firing that carries that time. The Watcher checks each Trader's price Alarms against Alpaca's 5-minute IEX bars, every `price_check_interval_minutes` of its `trader.toml` and only while the market is open: the first bar since the Alarm's Checkpoint whose high (up) or low (down) reaches the level fires it, with that bar's time, so a cross that reverses between checks still fires. Firings join the Trader's pending batch with Nudges: one arriving during a session goes into the next Wake, whose reason lists each Firing and Nudge with its time and age. Alarms have no expiry, so stopping keelx loses nothing: at startup, before any Wake, it fires the time Alarms that came due meanwhile with their original times, and scans each price Alarm's bars from its Checkpoint (market open or not), firing with the crossing bar's time. Each Trader gets everything it missed in one Wake.

```sh
curl localhost:8000/traders/swing/alarms                      # active Alarms: time soonest first, then price
curl -X DELETE localhost:8000/traders/swing/alarms/<alarm id>  # 204; 404 if not active
```

Sessions also list the `firing_ids` they delivered.

### Pausing a Trader

```sh
curl -X POST localhost:8000/traders/swing/pause   # no new session starts; Nudges and Firings are held
curl -X POST localhost:8000/traders/swing/resume  # everything held is delivered in one Wake
```

A session already running when a Trader is paused is left to finish. The pause survives a restart, and `GET /traders/{id}` shows `paused`. Across all Traders at most `KEELX_MAX_CONCURRENT_SESSIONS` sessions run at once; a Trader beyond the limit waits for a free slot, the one waiting longest first.

### Dreams

A Trader appends what it learns to its append-only `salient.md`; a Dream turns the new entries into its wiki, a graph of linked pages under `wiki/`, of which the Dream is the only writer. A Dream runs weekly at the `[dream]` `day` and `time` of `trader.toml` (in America/New_York), but only if the salient log has new entries since the last Dream; a Dream time missed while keelx was stopped is caught up once. You can also queue one at any time:

```sh
curl -X POST localhost:8000/traders/swing/dreams   # 202 {"id": "<session id>"}
curl localhost:8000/sessions/<session id>          # kind "dream": queued, running, then finished
```

A Dream is a session of its Trader: it waits while a Wake runs, Wakes wait while it runs, it takes one of the `KEELX_MAX_CONCURRENT_SESSIONS` slots, and a paused Trader holds it. A Trader has at most one Dream queued; queuing again returns that one. Its first message holds `dream.md` (the Trader's own Dream instructions, from the template: the page conventions live there), the salient entries added since the last Dream, the paths of the keelx transcripts of the Wakes since then (the session may read `logs/<id>/sessions/`) and the orders and fills since then, from Alpaca. It gets no MCP server: it neither trades nor sets Alarms.

Before a Dream, keelx copies `wiki/` to `backups/<id>/<session id>/`. If the Dream succeeds, the copy is deleted and the salient offset moves past the entries it read. If it fails, times out, or is cut off by a server stop (restored at the next start), the wiki is put back as it was and the offset stays, so the next Dream redoes the work. A copy that cannot be restored is kept there, and logged.

## Observability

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

### Telemetry with the otel-lgtm stack

```sh
docker compose up -d     # Grafana's otel-lgtm stack; GRAFANA_PORT=3001 if 3000 is taken
KEELX_TELEMETRY_ENDPOINT=http://127.0.0.1:4318 uv run keelx
```

Grafana is at http://127.0.0.1:3000 (admin/admin). The compose file turns on Prometheus' `otlp-native-delta-ingestion`: keelx and Claude Code send delta metrics, which a stock Prometheus drops.

- **Traces (Tempo).** A Wake is a `keelx.wake` span, from when its oldest Nudge or Firing arrived to the end of its session, around a `keelx.session` span for the run. A Dream is a `keelx.session` span alone. Claude Code's own spans (`claude_code.interaction`, `claude_code.llm_request`, `claude_code.tool`, beta) join the same trace under `keelx.session`. Find a session's trace with TraceQL `{ span.session_id = "<session id>" }`.
- **Metrics (Prometheus).** keelx records each session's totals once: `keelx_session_duration_seconds`, `keelx_session_{input,output,cache_write,cache_read}_tokens`, `keelx_session_turns`, `keelx_session_tool_calls`, `keelx_session_skills`, `keelx_session_trades` (histograms: one `_sum` sample is one session's value), and `keelx_session_skill_uses_total` per `skill`. Claude Code adds its own `claude_code_*` metrics, such as `claude_code_token_usage_tokens_total` and `claude_code_cost_usage_USD_total`.
- **Events (Loki).** Claude Code's events: prompts, API requests, tool results.

Everything carries `trader_id` and `session_id` (keelx's session ID, Claude Code's included); keelx's session metrics also carry `kind` (`wake` or `dream`) and `outcome`.

Each sample is one session, so these PromQL queries derive the session metrics over a window (here a week; `[1d]` for a day):

| Metric | PromQL |
|---|---|
| Average session duration | `avg(sum_over_time(keelx_session_duration_seconds_sum[7d]))` |
| Median session duration | `quantile(0.5, sum_over_time(keelx_session_duration_seconds_sum[7d]))` |
| Average / median tokens per session | the same with `keelx_session_input_tokens_sum` (or `output`, `cache_write`, `cache_read`) |
| Trades per session | `avg(sum_over_time(keelx_session_trades_sum[7d]))` |
| Sessions per day per Trader | `sum by (trader_id) (count_over_time(keelx_session_duration_seconds_count[1d]))` |
| Tool calls / skills per session | `avg(sum_over_time(keelx_session_tool_calls_sum[7d]))`, `avg(sum_over_time(keelx_session_skills_sum[7d]))` |
| Sessions using each skill | `sum by (skill) (sum_over_time(keelx_session_skill_uses_total[7d]))` |
| Cost per Trader (Claude Code) | `sum by (trader_id) (sum_over_time(claude_code_cost_usage_USD_total[7d]))` |

Filter by Trader with `{trader_id="swing"}`, or group with `by (trader_id)`. Metrics are sent every 15 seconds, so a session shows up shortly after it ends.

## Tests

```sh
uv run pytest
uv run mypy
```
