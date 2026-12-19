# keelx-ai
KeelX — a swing-trading portfolio-manager agent built on Claude Code and Alpaca, with deterministic risk controls. Paper trading only.

## Running keelx

keelx is a Python 3.12 project managed with [uv](https://docs.astral.sh/uv/). Start it yourself, on any OS:

```sh
uv sync
uv run uvicorn keelx.adapters.web.app:app     # or: uv run keelx
```

keelx refuses to start with more than one worker (`--workers` or `WEB_CONCURRENCY`): a second worker would fire every Alarm twice.

Settings come from environment variables:

| Variable | Default | |
| --- | --- | --- |
| `KEELX_DATA_DIR` | `~/.keelx` | Holds `traders/<id>/`, `secrets/`, `logs/` and the database |
| `KEELX_DATABASE_URL` | `sqlite:///<data dir>/keelx.db` | |
| `KEELX_TELEMETRY_ENDPOINT` | unset | OpenTelemetry endpoint |
| `KEELX_MAX_CONCURRENT_SESSIONS` | `2` | Sessions running at once, across all Traders |
| `KEELX_BIND_ADDRESS` | `127.0.0.1` | Used by `uv run keelx`; with plain `uvicorn`, pass `--host` |
| `KEELX_PORT` | `8000` | Used by `uv run keelx`; with plain `uvicorn`, pass `--port` |

v1 has no authentication: keep the bind address on localhost.

### Creating a Trader

```sh
curl -X POST localhost:8000/traders -H 'content-type: application/json' \
  -d '{"id": "swing", "alpaca_api_key": "PK...", "alpaca_secret_key": "..."}'
```

This builds `traders/swing/` from the template (`trader.toml`, `persona.md`, `notes.md`, `salient.md`, `wiki/index.md`, `dream.md`) and stores the Alpaca keys under `secrets/`, outside the Trader's folder. Edit the persona and settings as files. `GET /traders` and `GET /traders/{id}` never return credentials.

## Tests

```sh
uv run pytest
uv run mypy
```
