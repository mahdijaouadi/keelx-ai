"""Fakes for every external port of the keelx core.

Tests wire these into the core together with a real SQLite database in a
temp file.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from keelx.domain.broker import Account, Order, Position
from keelx.domain.harness import HarnessRequest, HarnessResult
from keelx.domain.market import Bar, MarketDay
from keelx.domain.trader import AlpacaCredentials
from keelx.domain.transcript import Event, Message, Transcript, Usage
from keelx.domain.wake import SessionOutcome


class FakeClock:
    """A clock the test controls and advances."""

    def __init__(self, now: datetime | None = None) -> None:
        self._now = now or datetime(2026, 1, 5, 14, 30, tzinfo=timezone.utc)

    def now(self) -> datetime:
        return self._now

    def advance(self, delta: timedelta) -> None:
        self._now += delta


@dataclass
class _ScriptedAccount:
    account: Account
    positions: list[Position]
    orders: list[Order]


DEFAULT_ACCOUNT = Account(
    equity=Decimal(100_000), cash=Decimal(100_000), buying_power=Decimal(200_000)
)


@dataclass
class FakeBroker:
    """Scripted account, positions and orders, per API key. An unscripted key
    has a fresh account with no positions and no orders."""

    accounts: dict[str, _ScriptedAccount] = field(default_factory=dict)
    # Raised by every call, to act like an unreachable broker.
    error: Exception | None = None
    # The API key of each call, in order.
    calls: list[str] = field(default_factory=list)

    def script(
        self,
        api_key: str,
        *,
        account: Account = DEFAULT_ACCOUNT,
        positions: list[Position] | None = None,
        orders: list[Order] | None = None,
    ) -> None:
        self.accounts[api_key] = _ScriptedAccount(account, positions or [], orders or [])

    def _scripted(self, credentials: AlpacaCredentials) -> _ScriptedAccount:
        self.calls.append(credentials.api_key)
        if self.error is not None:
            raise self.error
        return self.accounts.get(credentials.api_key, _ScriptedAccount(DEFAULT_ACCOUNT, [], []))

    def account(self, credentials: AlpacaCredentials) -> Account:
        return self._scripted(credentials).account

    def positions(self, credentials: AlpacaCredentials) -> list[Position]:
        return list(self._scripted(credentials).positions)

    def orders(
        self, credentials: AlpacaCredentials, start: datetime, end: datetime
    ) -> list[Order]:
        orders = self._scripted(credentials).orders
        return sorted(
            (o for o in orders if start <= o.created_at < end), key=lambda o: o.created_at
        )


def regular_day(day: date) -> MarketDay:
    """A full winter session: 09:30 to 16:00 in New York, 14:30 to 21:00 UTC."""
    return MarketDay(
        date=day,
        open=datetime(day.year, day.month, day.day, 14, 30, tzinfo=timezone.utc),
        close=datetime(day.year, day.month, day.day, 21, 0, tzinfo=timezone.utc),
    )


def _weekdays_of_january_2026() -> list[MarketDay]:
    days = (date(2026, 1, 1) + timedelta(days=i) for i in range(31))
    return [regular_day(d) for d in days if d.weekday() < 5]


@dataclass(frozen=True)
class BarsCall:
    api_key: str
    symbol: str
    start: datetime
    end: datetime


@dataclass
class FakeMarketData:
    """Scripted bars and market calendar. By default the market is open on
    every weekday of January 2026, for a full session, and no symbol has bars."""

    days: list[MarketDay] = field(default_factory=_weekdays_of_january_2026)
    bars_by_symbol: dict[str, list[Bar]] = field(default_factory=dict)
    # Raised by every call, to act like an unreachable provider.
    error: Exception | None = None
    bars_calls: list[BarsCall] = field(default_factory=list)

    def script_bar(self, symbol: str, time: datetime, *, high: str, low: str) -> None:
        """A 5-minute bar starting at `time`, ranging from `low` to `high`."""
        bar = Bar(
            time=time, open=Decimal(low), high=Decimal(high), low=Decimal(low), close=Decimal(high)
        )
        self.bars_by_symbol.setdefault(symbol, []).append(bar)

    def bars(
        self, credentials: AlpacaCredentials, symbol: str, start: datetime, end: datetime
    ) -> list[Bar]:
        self.bars_calls.append(BarsCall(credentials.api_key, symbol, start, end))
        if self.error is not None:
            raise self.error
        assert start.tzinfo is not None and end.tzinfo is not None
        return sorted(
            (b for b in self.bars_by_symbol.get(symbol, []) if start <= b.time < end),
            key=lambda b: b.time,
        )

    def calendar(self, credentials: AlpacaCredentials, start: date, end: date) -> list[MarketDay]:
        if self.error is not None:
            raise self.error
        return [d for d in self.days if start <= d.date <= end]



@dataclass
class ScriptedSession:
    reply: str | None = "Done."
    outcome: SessionOutcome = "succeeded"
    error: str | None = None
    raises: Exception | None = None
    during: Callable[[HarnessRequest], None] | None = None
    events: tuple[Event, ...] | None = None
    usage: Usage = field(default_factory=lambda: Usage(input_tokens=100, output_tokens=20))


@dataclass
class FakeHarness:
    """Records each session it is asked to run and replays scripted outcomes,
    in order. Unscripted sessions succeed with the reply "Done."."""

    requests: list[HarnessRequest] = field(default_factory=list)
    scripted: list[ScriptedSession] = field(default_factory=list)
    most_running_at_once: dict[str, int] = field(default_factory=dict)
    # Across every Trader.
    most_running_in_total: int = 0
    running_in_total: int = 0
    _running_by_trader: dict[str, int] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def script(
        self,
        reply: str | None = "Done.",
        *,
        outcome: SessionOutcome = "succeeded",
        error: str | None = None,
        raises: Exception | None = None,
        during: Callable[[HarnessRequest], None] | None = None,
        events: tuple[Event, ...] | None = None,
        usage: Usage | None = None,
    ) -> None:
        """Queue the outcome of the next unscripted session. `during` runs while
        the session is running, to act like the outside world meanwhile.
        `events` replaces the transcript's default single reply message, and
        `usage` its default usage of 100 input and 20 output tokens."""
        script = ScriptedSession(reply, outcome, error, raises, during, events)
        if usage is not None:
            script.usage = usage
        self.scripted.append(script)

    def run(self, request: HarnessRequest) -> HarnessResult:
        trader = request.trader_id
        with self._lock:  # The threaded runner runs sessions in parallel.
            self.requests.append(request)
            script = self.scripted.pop(0) if self.scripted else ScriptedSession()
            self._running_by_trader[trader] = self._running_by_trader.get(trader, 0) + 1
            self.most_running_at_once[trader] = max(
                self.most_running_at_once.get(trader, 0), self._running_by_trader[trader]
            )
            self.running_in_total += 1
            self.most_running_in_total = max(self.most_running_in_total, self.running_in_total)
        try:
            if script.during is not None:
                script.during(request)
            if script.raises is not None:
                raise script.raises
        finally:
            with self._lock:
                self._running_by_trader[trader] -= 1
                self.running_in_total -= 1
        events = script.events
        if events is None:
            events = (Message("assistant", script.reply),) if script.reply else ()
        return HarnessResult(
            outcome=script.outcome,
            transcript=Transcript(
                input=request.input_message,
                events=events,
                final_reply=script.reply,
                usage=script.usage,
            ),
            raw_output=f"fake raw output of session {request.session_id}",
            error=script.error,
        )
