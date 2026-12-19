"""Alarms a Trader sets to wake itself, and the Firings they produce."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal

from .market import Bar

AlarmKind = Literal["time", "price"]
# An Alarm is one-shot: it leaves "active" once, and for good.
AlarmStatus = Literal["active", "fired", "cancelled"]
PriceDirection = Literal["up", "down"]


class InvalidAlarm(ValueError):
    pass


class AlarmNotFound(Exception):
    def __init__(self, alarm_id: str) -> None:
        super().__init__(f"Alarm {alarm_id!r} not found")
        self.alarm_id = alarm_id


@dataclass(frozen=True)
class PriceLevel:
    """What a price Alarm waits for: `symbol` trading at or above `level`
    (direction up), or at or below it (direction down)."""

    symbol: str
    level: Decimal
    direction: PriceDirection

    def reached_in(self, bar: Bar) -> bool:
        if self.direction == "up":
            return bar.high >= self.level
        return bar.low <= self.level

    def describe(self) -> str:
        side = "at or above" if self.direction == "up" else "at or below"
        return f"{self.symbol} {side} {self.level}"


@dataclass(frozen=True)
class Alarm:
    """A time Alarm fires once, at `fire_at`. A price Alarm fires once, the
    first time a bar reaches its `price` level; the Watcher has scanned its bars
    up to `checkpoint`. Alarms have no expiry: one that came due while keelx
    was not looking still fires, with that time."""

    id: str
    trader_id: str
    kind: AlarmKind
    created_at: datetime
    fire_at: datetime | None = None
    price: PriceLevel | None = None
    checkpoint: datetime | None = None
    note: str | None = None
    status: AlarmStatus = "active"


@dataclass(frozen=True)
class Firing:
    """An Alarm whose condition was met at `fired_at`. Pending until a Wake
    session takes it, like a Nudge."""

    id: str
    trader_id: str
    alarm_id: str
    kind: AlarmKind
    fired_at: datetime
    note: str | None = None
    price: PriceLevel | None = None
