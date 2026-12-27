# keelx-ai
KeelX — a swing-trading portfolio-manager agent built on Claude Code and Alpaca, with deterministic risk controls. Paper trading only.

## Getting started

### 1. Prerequisites

- [uv](https://docs.astral.sh/uv/) (it installs Python 3.12 for you). `uvx` comes with it, and each session uses it to run the Alpaca MCP server.
- The `claude` command (Claude Code), installed and logged in. Every session runs it.
- Alpaca **paper trading** API keys, one pair per Trader.
- Optional: Docker, only if you want to see traces in Grafana.

### 2. Install and start keelx

```sh
git clone https://github.com/mahdijaouadi/keelx-ai.git
cd keelx-ai
uv sync
uv run keelx          # serves the API on http://127.0.0.1:8000; leave it running
```

With no environment variables set, keelx keeps everything in `~/.keelx` and sends no telemetry. That is all you need for a first run.

### 3. Create a Trader and wake it

In a second terminal:

```sh
curl -X POST localhost:8000/traders -H 'content-type: application/json' \
  -d '{"id": "swing", "alpaca_api_key": "PK...", "alpaca_secret_key": "..."}'
curl -X POST localhost:8000/traders/swing/nudges -H 'content-type: application/json' \
  -d '{"message": "How is the market looking?"}'
curl localhost:8000/traders/swing/sessions       # wait for the session to finish
curl localhost:8000/sessions/<session id>        # its reply, outcome and totals
```

Edit the Trader's persona and settings as files in `~/.keelx/traders/swing/`.

### 4. Optional: see the session's trace

```sh
docker compose up -d                                     # GRAFANA_PORT=3001 docker compose up -d if port 3000 is taken
export KEELX_TELEMETRY_ENDPOINT=http://127.0.0.1:4318
export KEELX_FULL_ACCESS=1
uv run keelx  # restart keelx with telemetry on
```

Send another Nudge, then in Grafana (http://127.0.0.1:3000, admin/admin) open Explore, pick Tempo and run the TraceQL query `{ span.session_id = "<session id>" }`. See [Telemetry with the otel-lgtm stack](#telemetry-with-the-otel-lgtm-stack).

### Environment variables: when to set them

Every setting has a working default, so a first run needs none of them. keelx reads them from the environment when it starts; it does not read a `.env` file.

| Variable | Leave it unset when… | Set it when… |
| --- | --- | --- |
| `KEELX_DATA_DIR` | you're happy with `~/.keelx` (in your home folder, hidden because of the dot). | you want the data somewhere else, such as a separate folder to experiment in. Use the same value every time you start keelx: another folder means another set of Traders. |
| `KEELX_DATABASE_URL` | almost always: the database is `keelx.db` inside the data folder. | you need the SQLite file outside the data folder. |
| `KEELX_TELEMETRY_ENDPOINT` | you don't need traces. keelx and Claude Code then send nothing, and sessions, totals and transcripts work exactly the same. | you run the otel-lgtm stack (or another OTLP/HTTP collector) and want traces and Claude Code's events: `http://127.0.0.1:4318`. |
| `KEELX_MAX_CONCURRENT_SESSIONS` | 2 sessions at once, across all Traders, is fine. | you run many Traders and want more sessions in parallel, or 1 to save on Claude usage. |
| `KEELX_BIND_ADDRESS` | keelx is only used from this machine, which is the safe choice because there is no authentication. | you really mean to listen elsewhere. Keep it on localhost unless you know why. |
| `KEELX_PORT` | port 8000 is free. | 8000 is taken. With plain `uvicorn`, pass the same `--port` too, because sessions reach their Alarm MCP endpoint on this port. |
| `KEELX_FULL_ACCESS` | Traders only need their Alpaca and Alarm tools and their own files. Anything else that needs approval, such as running Python or searching the web, is refused. | you want every Trader's Wakes to run any command and use the web: `1`. They then run unattended as your user and can reach everything you can, including your SSH keys, cloud logins and every Trader's Alpaca keys, while reading web pages that may try to steer them. |

On Linux and macOS, set a variable for one run with `KEELX_PORT=8001 uv run keelx`, or for the whole terminal with `export KEELX_PORT=8001`. On Windows PowerShell, use `$env:KEELX_PORT = "8001"`.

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
| `KEELX_TELEMETRY_ENDPOINT` | unset | OTLP/HTTP endpoint for traces (keelx's and Claude Code's) and Claude Code's events, such as `http://127.0.0.1:4318`; unset sends none |
| `KEELX_MAX_CONCURRENT_SESSIONS` | `2` | Sessions running at once, across all Traders |
| `KEELX_BIND_ADDRESS` | `127.0.0.1` | Used by `uv run keelx`; with plain `uvicorn`, pass `--host` too |
| `KEELX_PORT` | `8000` | Used by `uv run keelx`; with plain `uvicorn`, pass the same `--port` |
| `KEELX_FULL_ACCESS` | `0` | `1` lets every Trader's Wakes use any tool without approval, as the user running keelx; Dreams stay restricted |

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

## Tests

```sh
uv run pytest
uv run mypy
```
