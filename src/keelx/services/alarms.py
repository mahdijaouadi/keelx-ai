"""The application service for Alarms, behind both the HTTP API and each
Trader's MCP endpoint. Every call is scoped to one Trader: a Trader can never
see or change another Trader's Alarms."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import datetime, timezone

from keelx.domain.alarm import Alarm, AlarmNotFound, InvalidAlarm
from keelx.domain.ports import Clock, Store

from .traders import TraderService


class AlarmService:
    def __init__(
        self,
        *,
        store: Store,
        clock: Clock,
        traders: TraderService,
        on_change: Callable[[], None] = lambda: None,
    ) -> None:
        self._store = store
        self._clock = clock
        self._traders = traders
        # Tells the Scheduler its next due time may have changed.
        self._on_change = on_change

    def set_time_alarm(
        self,
        trader_id: str,
        fire_at: datetime,
        *,
        expires_at: datetime | None = None,
        note: str | None = None,
    ) -> Alarm:
        """A one-shot Alarm that wakes the Trader at exactly `fire_at`. Past
        `expires_at`, an Alarm that has not fired yet is dropped instead."""
        self._traders.get_trader(trader_id)
        now = self._clock.now()
        _require_timezone("fire_at", fire_at)
        if fire_at <= now:
            raise InvalidAlarm(f"fire_at {fire_at.isoformat()} is not in the future")
        if expires_at is not None:
            _require_timezone("expires_at", expires_at)
            if expires_at <= fire_at:
                raise InvalidAlarm("expires_at must be after fire_at")
        alarm = Alarm(
            id=uuid.uuid4().hex,
            trader_id=trader_id,
            kind="time",
            # Kept in UTC, the same whichever offset the Trader gave.
            fire_at=fire_at.astimezone(timezone.utc),
            expires_at=expires_at.astimezone(timezone.utc) if expires_at else None,
            note=(note or "").strip() or None,
            created_at=now,
        )
        self._store.alarms.add(alarm)
        self._on_change()
        return alarm

    def list_alarms(self, trader_id: str) -> list[Alarm]:
        """The Trader's active Alarms, soonest first."""
        self._traders.get_trader(trader_id)
        return self._store.alarms.list_active(trader_id)

    def cancel_alarm(self, trader_id: str, alarm_id: str) -> None:
        """Cancel one of the Trader's active Alarms. An Alarm of another Trader,
        or one that has already fired, expired or been cancelled, is not found."""
        self._traders.get_trader(trader_id)
        if not self._store.alarms.cancel(trader_id, alarm_id):
            raise AlarmNotFound(alarm_id)
        self._on_change()


def _require_timezone(name: str, moment: datetime) -> None:
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise InvalidAlarm(f"{name} needs a timezone offset, for example 2026-01-05T15:30:00-05:00")
