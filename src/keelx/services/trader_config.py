"""Reads the settings a Trader keeps in its own `trader.toml`."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from datetime import time, timedelta
from pathlib import Path
from typing import Any

DEFAULT_SESSION_TIMEOUT = timedelta(minutes=30)
DEFAULT_PRICE_CHECK_INTERVAL = timedelta(minutes=180)
DEFAULT_DREAM_DAY = 6  # Sunday
DEFAULT_DREAM_TIME = time(18, 0)

_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


@dataclass(frozen=True)
class TraderConfig:
    session_timeout: timedelta = DEFAULT_SESSION_TIMEOUT
    price_check_interval: timedelta = DEFAULT_PRICE_CHECK_INTERVAL
    # The weekly Dream, in America/New_York: a weekday (Monday is 0) and a time.
    dream_day: int = DEFAULT_DREAM_DAY
    dream_time: time = DEFAULT_DREAM_TIME


def load_trader_config(folder: Path) -> TraderConfig:
    """Read on every session start and every Watcher pass, so edits take effect
    without a restart."""
    path = folder / "trader.toml"
    data = tomllib.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    dream = data.get("dream", {})
    return TraderConfig(
        session_timeout=_minutes(
            path,
            "harness.session_timeout_minutes",
            data.get("harness", {}).get("session_timeout_minutes"),
            DEFAULT_SESSION_TIMEOUT,
        ),
        price_check_interval=_minutes(
            path,
            "price_check_interval_minutes",
            data.get("price_check_interval_minutes"),
            DEFAULT_PRICE_CHECK_INTERVAL,
        ),
        dream_day=_day(path, dream.get("day")),
        dream_time=_time(path, dream.get("time")),
    )


def _day(path: Path, day: Any) -> int:
    if day is None:
        return DEFAULT_DREAM_DAY
    if not isinstance(day, str) or day.strip().lower() not in _DAYS:
        raise ValueError(f"{path}: dream.day must be a day of the week, got {day!r}")
    return _DAYS.index(day.strip().lower())


def _time(path: Path, value: Any) -> time:
    if value is None:
        return DEFAULT_DREAM_TIME
    if isinstance(value, time):  # A TOML local time, unquoted.
        return value.replace(second=0, microsecond=0)
    try:
        hours, minutes = str(value).split(":")
        return time(int(hours), int(minutes))
    except ValueError:
        raise ValueError(f"{path}: dream.time must be HH:MM, got {value!r}") from None


def _minutes(path: Path, name: str, minutes: Any, default: timedelta) -> timedelta:
    if minutes is None:
        return default
    if isinstance(minutes, bool) or not isinstance(minutes, (int, float)) or minutes <= 0:
        raise ValueError(f"{path}: {name} must be a positive number, got {minutes!r}")
    return timedelta(minutes=minutes)
