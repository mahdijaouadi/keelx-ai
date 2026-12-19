"""Reads the settings a Trader keeps in its own `trader.toml`."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

DEFAULT_SESSION_TIMEOUT = timedelta(minutes=30)
DEFAULT_PRICE_CHECK_INTERVAL = timedelta(minutes=180)


@dataclass(frozen=True)
class TraderConfig:
    session_timeout: timedelta = DEFAULT_SESSION_TIMEOUT
    price_check_interval: timedelta = DEFAULT_PRICE_CHECK_INTERVAL


def load_trader_config(folder: Path) -> TraderConfig:
    """Read on every session start and every Watcher pass, so edits take effect
    without a restart."""
    path = folder / "trader.toml"
    data = tomllib.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    return TraderConfig(
        session_timeout=_minutes(
            path, "harness.session_timeout_minutes",
            data.get("harness", {}).get("session_timeout_minutes"),
            DEFAULT_SESSION_TIMEOUT,
        ),
        price_check_interval=_minutes(
            path, "price_check_interval_minutes",
            data.get("price_check_interval_minutes"),
            DEFAULT_PRICE_CHECK_INTERVAL,
        ),
    )


def _minutes(path: Path, name: str, minutes: Any, default: timedelta) -> timedelta:
    if minutes is None:
        return default
    if isinstance(minutes, bool) or not isinstance(minutes, (int, float)) or minutes <= 0:
        raise ValueError(f"{path}: {name} must be a positive number, got {minutes!r}")
    return timedelta(minutes=minutes)
