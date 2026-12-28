# Architecture

keelx is one Python process with a hexagonal layout: the core defines the interfaces it needs, and adapters implement them.

Under `src/keelx/`:

- `domain/`: the Trader, Alarms and Firings, Nudges, Sessions, the keelx transcript format and the ports (interfaces) the core needs.
- `services/`: the application services, behind every inbound adapter.
- `adapters/inbound/`: what drives the core (the FastAPI web API and each Trader's Alarm MCP endpoint).
- `adapters/outbound/`: what the core drives, one implementation per port (SQLite Store, secrets files, system clock, Claude Code Harness, Alpaca Broker).
- `config/`: settings, the single-worker guard and the Trader folder template.
- `core.py`: builds the services and wires them to their adapters. It is given most of them, and builds the SQLite Store and the secrets files itself.
- `app.py`: the entry point for uvicorn.

`domain/` and `services/` never import from `adapters/` or `config/`, nor any framework.

## Decisions

- [ADR 0001: The harness is behind a port](adr/0001-harness-behind-a-port.md)
- [ADR 0002: One in-process server with a single worker](adr/0002-one-in-process-server-with-a-single-worker.md)
- [ADR 0003: No risk limits enforced in code](adr/0003-no-risk-limits-enforced-in-code.md)
