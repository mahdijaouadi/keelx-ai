"""Reads the settings a Trader keeps in its own `trader.toml`."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

DEFAULT_SESSION_TIMEOUT = timedelta(minutes=30)


@dataclass(frozen=True)
class TraderConfig:
    session_timeout: timedelta = DEFAULT_SESSION_TIMEOUT


def load_trader_config(folder: Path) -> TraderConfig:
    """Read on every session start, so edits take effect without a restart."""
    path = folder / "trader.toml"
    data = tomllib.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    minutes = data.get("harness", {}).get("session_timeout_minutes")
    if minutes is None:
        return TraderConfig()
    if isinstance(minutes, bool) or not isinstance(minutes, (int, float)) or minutes <= 0:
        raise ValueError(
            f"{path}: harness.session_timeout_minutes must be a positive number, got {minutes!r}"
        )
    return TraderConfig(session_timeout=timedelta(minutes=minutes))
