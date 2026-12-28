"""What the MarketData port reports: price bars and the market calendar."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal


@dataclass(frozen=True)
class Bar:
    """A 5-minute bar, timestamped with its start: it covers [time, time + 5 minutes)."""

    time: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal


@dataclass(frozen=True)
class MarketDay:
    """One trading day's regular session, early closes included."""

    date: date
    open: datetime
    close: datetime

    def is_open_at(self, moment: datetime) -> bool:
        return self.open <= moment < self.close
