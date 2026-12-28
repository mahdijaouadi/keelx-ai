# Contributing to keelx

Thanks for helping. Bug reports, ideas, documentation and code are all welcome.

## Before you start

- For a bug, open an issue with the steps to reproduce it, what you expected, what happened, and your OS and keelx commit. Remove Alpaca keys and account details from anything you paste, including logs and transcripts.
- For a new feature or a larger change, open an issue first, so we can agree on the approach before you write the code. Small fixes can go straight to a pull request.
- Issues labelled [`good first issue`](https://github.com/mahdijaouadi/keelx-ai/labels/good%20first%20issue) are a good place to start.

## Set up

You need [uv](https://docs.astral.sh/uv/), which installs Python 3.12 for you.

```sh
git clone https://github.com/mahdijaouadi/keelx-ai.git   # or your fork
cd keelx-ai
uv sync
uv run pytest
```

The tests need neither the `claude` command nor Alpaca keys. To run keelx itself, see [Getting started](README.md#getting-started).

## Check your change

There is no CI yet, so run these before you open a pull request:

```sh
uv run ruff check --fix
uv run ruff format
uv run mypy
uv run pytest
```

## How the code is organised

Read [Architecture](docs/architecture.md) first. In short:

- `domain/` and `services/` never import from `adapters/` or `config/`, nor any framework. What the core needs from outside goes through a port in `domain/ports.py`.
- Code specific to Claude Code belongs in its adapter, not in the core.
- keelx runs on Linux, macOS and Windows: use `pathlib`, and don't rely on one system's features.
- Use the terms of the [glossary](GLOSSARY.md) in code, tests and docs.
- Credentials must never appear in an API response, a log or a command line.

A decision that is hard to reverse, or would surprise a later reader, gets a short record in `docs/adr/`. If your change contradicts an existing one, say so in the issue.

## Tests

Test behaviour from the outside: act through the application services, then check what the fakes received and what was recorded. `tests/conftest.py` wires the core to the fakes in `tests/fakes.py` and a real SQLite database in a temporary folder. Fix a bug with a test that fails without the fix.

## Pull requests

- Branch from `main` and keep each pull request to one change.
- Say what changes and why, and link the issue (`Closes #12`).
- Update the docs when behaviour changes.

By contributing, you agree that your contributions are licensed under the [Apache License 2.0](LICENSE).
