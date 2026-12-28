# Configuration

Every setting has a working default, so a first run needs none of them. keelx reads them from the environment when it starts; it does not read a `.env` file.

| Variable | Default | Leave it unset when… | Set it when… |
| --- | --- | --- | --- |
| `KEELX_DATA_DIR` | `~/.keelx` | you're happy with `~/.keelx` (in your home folder, hidden because of the dot). | you want the data somewhere else, such as a separate folder to experiment in. Use the same value every time you start keelx: another folder means another set of Traders. |
| `KEELX_DATABASE_URL` | `sqlite:///<data dir>/keelx.db` | almost always: the database is `keelx.db` inside the data folder. | you need the SQLite file outside the data folder. |
| `KEELX_TELEMETRY_ENDPOINT` | unset | you don't need traces. keelx and Claude Code then send nothing, and sessions, totals and transcripts work exactly the same. | you run the otel-lgtm stack (or another OTLP/HTTP collector) and want traces and Claude Code's events: `http://127.0.0.1:4318`. |
| `KEELX_MAX_CONCURRENT_SESSIONS` | `2` | 2 sessions at once, across all Traders, is fine. | you run many Traders and want more sessions in parallel, or 1 to save on Claude usage. |
| `KEELX_BIND_ADDRESS` | `127.0.0.1` | keelx is only used from this machine, which is the safe choice because there is no authentication. | you really mean to listen elsewhere. Keep it on localhost unless you know why. |
| `KEELX_PORT` | `8000` | port 8000 is free. | 8000 is taken. With plain `uvicorn`, pass the same `--port` too, because sessions reach their Alarm MCP endpoint on this port. |
| `KEELX_FULL_ACCESS` | `0` | Traders only need their Alpaca and Alarm tools and their own files. Anything else that needs approval, such as running Python or searching the web, is refused. | you want every Trader's Wakes to run any command and use the web: `1`. They then run unattended as your user and can reach everything you can, including your SSH keys, cloud logins and every Trader's Alpaca keys, while reading web pages that may try to steer them. Dreams stay restricted. |

On Linux and macOS, set a variable for one run with `KEELX_PORT=8001 uv run keelx`, or for the whole terminal with `export KEELX_PORT=8001`. On Windows PowerShell, use `$env:KEELX_PORT = "8001"`.

The data folder holds `traders/<id>/`, `secrets/`, `logs/`, `backups/` and the database. Each Trader's own settings are in its `trader.toml`; see [Using keelx](usage.md).

## Running with plain uvicorn

`uv run keelx` uses `KEELX_BIND_ADDRESS` and `KEELX_PORT`. You can also start keelx with:

```sh
uv run uvicorn keelx.app:app
```

Sessions reach their Alarm MCP endpoint at `http://<bind address>:<port>` (loopback for `0.0.0.0`), so when you start plain `uvicorn` with another `--host` or `--port`, set `KEELX_BIND_ADDRESS` and `KEELX_PORT` to match.

keelx refuses to start with more than one worker (`--workers` or `WEB_CONCURRENCY`): a second worker would fire every Alarm twice ([ADR 0002](adr/0002-one-in-process-server-with-a-single-worker.md)).

## Which requests keelx accepts

v1 has no authentication: keep the bind address on localhost. Any program that can reach keelx's port can use its API.

A web page open in your browser can reach localhost too, so keelx refuses the requests such a page could forge:

- The `Host` must be a loopback name (`127.0.0.1`, `localhost` or `[::1]`) or the bind address; otherwise the answer is 421. With `0.0.0.0` or `::`, any IP address is accepted too, but no other name: to reach keelx by a host name, set `KEELX_BIND_ADDRESS` to it.
- An `Origin`, which browsers send, must be keelx's own address; otherwise the answer is 403. A page served from another port of the same machine is refused.

Neither affects `curl` or a Trader's sessions.
