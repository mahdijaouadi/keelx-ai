"""Fakes for every external port of the keelx core.

Tests wire these into the core together with a real SQLite database in a
temp file. Fakes grow with the ports: the Broker, MarketData and Harness
ports gain their methods in the tickets that first use them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone


class FakeClock:
    """A clock the test controls and advances."""

    def __init__(self, now: datetime | None = None) -> None:
        self._now = now or datetime(2026, 1, 5, 14, 30, tzinfo=timezone.utc)

    def now(self) -> datetime:
        return self._now

    def advance(self, delta: timedelta) -> None:
        self._now += delta


@dataclass
class FakeBroker:
    """Scripted account, positions and orders."""


@dataclass
class FakeMarketData:
    """Scripted bars and market calendar."""


@dataclass
class FakeHarness:
    """Records each session it is asked to run and replays scripted outcomes."""

    sessions: list[object] = field(default_factory=list)
