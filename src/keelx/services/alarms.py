"""The application service for Alarms, behind both the HTTP API and each
Trader's MCP endpoint. Every call is scoped to one Trader: a Trader can never
see or change another Trader's Alarms."""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from decimal import Decimal

from keelx.domain.alarm import (
    Alarm,
    AlarmNotFound,
    InvalidAlarm,
    PriceDirection,
    PriceLevel,
)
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
        note: str | None = None,
    ) -> Alarm:
        """A one-shot Alarm that wakes the Trader at exactly `fire_at`."""
        self._traders.get_trader(trader_id)
        now = self._clock.now()
        _require_timezone("fire_at", fire_at)
        if fire_at <= now:
            raise InvalidAlarm(f"fire_at {fire_at.isoformat()} is not in the future")
        alarm = Alarm(
            id=uuid.uuid4().hex,
            trader_id=trader_id,
            kind="time",
            # Kept in UTC, the same whichever offset the Trader gave.
            fire_at=fire_at.astimezone(timezone.utc),
            note=(note or "").strip() or None,
            created_at=now,
        )
        self._store.alarms.add(alarm)
        self._on_change()
        return alarm

    def set_price_alarm(
        self,
        trader_id: str,
        symbol: str,
        level: Decimal,
        direction: PriceDirection,
        *,
        note: str | None = None,
    ) -> Alarm:
        """A one-shot Alarm that wakes the Trader the first time `symbol` trades
        at or above `level` (direction up) or at or below it (direction down).
        The Watcher looks at prices from the moment it is set."""
        self._traders.get_trader(trader_id)
        symbol = symbol.strip().upper()
        if not _SYMBOL.fullmatch(symbol):
            raise InvalidAlarm(f"Invalid symbol {symbol!r}: give a US stock ticker such as AAPL")
        if not level.is_finite() or level <= 0:
            raise InvalidAlarm(f"level must be a positive price, got {level}")
        if direction not in ("up", "down"):
            raise InvalidAlarm(f"direction must be 'up' or 'down', got {direction!r}")
        now = self._clock.now()
        alarm = Alarm(
            id=uuid.uuid4().hex,
            trader_id=trader_id,
            kind="price",
            price=PriceLevel(symbol=symbol, level=level, direction=direction),
            checkpoint=now,
            note=(note or "").strip() or None,
            created_at=now,
        )
        self._store.alarms.add(alarm)
        return alarm

    def list_alarms(self, trader_id: str) -> list[Alarm]:
        """The Trader's active Alarms: time Alarms soonest first, then price
        Alarms oldest first."""
        self._traders.get_trader(trader_id)
        return self._store.alarms.list_active(trader_id)

    def cancel_alarm(self, trader_id: str, alarm_id: str) -> None:
        """Cancel one of the Trader's active Alarms. An Alarm of another Trader,
        or one that has already fired or been cancelled, is not found."""
        self._traders.get_trader(trader_id)
        if not self._store.alarms.cancel(trader_id, alarm_id):
            raise AlarmNotFound(alarm_id)
        self._on_change()


_SYMBOL = re.compile(r"[A-Z][A-Z0-9.]{0,9}")


def _require_timezone(name: str, moment: datetime) -> None:
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise InvalidAlarm(f"{name} needs a timezone offset, for example 2026-01-05T15:30:00-05:00")
