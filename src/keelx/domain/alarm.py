"""Alarms a Trader sets to wake itself, and the Firings they produce."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

AlarmKind = Literal["time"]
# An Alarm is one-shot: it leaves "active" once, and for good.
AlarmStatus = Literal["active", "fired", "cancelled", "expired"]


class InvalidAlarm(ValueError):
    pass


class AlarmNotFound(Exception):
    def __init__(self, alarm_id: str) -> None:
        super().__init__(f"Alarm {alarm_id!r} not found")
        self.alarm_id = alarm_id


@dataclass(frozen=True)
class Alarm:
    """A time Alarm fires once, at `fire_at`. One whose `expires_at` has passed
    before it could fire is dropped instead."""

    id: str
    trader_id: str
    kind: AlarmKind
    fire_at: datetime
    created_at: datetime
    expires_at: datetime | None = None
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
