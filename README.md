# keelx-ai

KeelX is a portable web server that runs autonomous AI Traders, built on Claude Code and Alpaca. Each Trader has its own persona, memory and paper trading account, and sets its own time and price Alarms to wake itself up.

> [!WARNING]
> **Disclaimer.** keelx is experimental software, for research and education. Nothing in it, or produced by it, is financial advice.
>
> - **Paper trading only.** It is built for Alpaca paper accounts and is not meant to trade real money.
> - **No risk limits in code.** An AI model decides what to trade; the only risk rules are the ones you write in a Trader's persona.
> - **No authentication.** Keep it on localhost.
> - **Not affiliated** with, or endorsed by, Anthropic or Alpaca.
>
> It comes with no warranty; you use it at your own risk.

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
uv run keelx  # restart keelx with telemetry on
```

Send another Nudge, then in Grafana (http://127.0.0.1:3000, admin/admin) open Explore, pick Tempo and run the TraceQL query `{ span.session_id = "<session id>" }`. See [Observability](docs/observability.md).

## Documentation

- [Using keelx](docs/usage.md): Traders, Nudges, Alarms, pausing and Dreams
- [Configuration](docs/configuration.md): environment variables and ways to start keelx
- [Observability](docs/observability.md): session totals, traces and events
- [Architecture](docs/architecture.md): code layout and design decisions
- [Glossary](GLOSSARY.md): what Trader, Wake, Dream, Firing and the rest mean

## Contributing

Contributions are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[Apache License 2.0](LICENSE)
