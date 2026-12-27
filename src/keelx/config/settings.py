"""Server settings, read from environment variables."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

ENV_PREFIX = "KEELX_"


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    database_url: str | None = None
    telemetry_endpoint: str | None = None
    max_concurrent_sessions: int = 2
    bind_address: str = "127.0.0.1"
    port: int = 8000
    # Wakes may use every tool their harness has, with nobody asked to approve.
    full_access: bool = False

    @property
    def traders_dir(self) -> Path:
        return self.data_dir / "traders"

    @property
    def secrets_dir(self) -> Path:
        return self.data_dir / "secrets"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def backups_dir(self) -> Path:
        """Where a Trader's wiki is copied aside while its Dream runs."""
        return self.data_dir / "backups"

    @property
    def server_url(self) -> str:
        """How sessions on this machine reach keelx, for their Alarm MCP endpoint.
        A wildcard bind address is reached through the loopback address."""
        host = {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(self.bind_address, self.bind_address)
        if ":" in host:
            host = f"[{host}]"
        return f"http://{host}:{self.port}"

    @property
    def resolved_database_url(self) -> str:
        if self.database_url:
            return self.database_url
        return "sqlite:///" + (self.data_dir / "keelx.db").as_posix()

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> Settings:
        env = os.environ if environ is None else environ

        def get(name: str) -> str | None:
            value = env.get(ENV_PREFIX + name, "").strip()
            return value or None

        data_dir = Path(get("DATA_DIR") or Path.home() / ".keelx").expanduser()
        return cls(
            data_dir=data_dir,
            database_url=get("DATABASE_URL"),
            telemetry_endpoint=get("TELEMETRY_ENDPOINT"),
            max_concurrent_sessions=_positive_int(
                "MAX_CONCURRENT_SESSIONS", get("MAX_CONCURRENT_SESSIONS"), 2
            ),
            bind_address=get("BIND_ADDRESS") or "127.0.0.1",
            port=_positive_int("PORT", get("PORT"), 8000),
            full_access=_flag("FULL_ACCESS", get("FULL_ACCESS")),
        )


def _flag(name: str, raw: str | None) -> bool:
    if raw is None or raw.lower() in ("0", "false"):
        return False
    if raw.lower() in ("1", "true"):
        return True
    raise ValueError(f"{ENV_PREFIX}{name} must be 1, true, 0 or false, got {raw!r}")


def _positive_int(name: str, raw: str | None, default: int) -> int:
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ValueError(f"{ENV_PREFIX}{name} must be an integer, got {raw!r}") from None
    if value < 1:
        raise ValueError(f"{ENV_PREFIX}{name} must be at least 1, got {value}")
    return value
