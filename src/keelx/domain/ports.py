"""Ports: the interfaces the core needs from the outside world."""

from __future__ import annotations

from datetime import date, datetime
from typing import Protocol

from .alarm import Alarm, Firing
from .broker import Account, Order, Position
from .harness import HarnessRequest, HarnessResult
from .market import Bar, MarketDay
from .trader import AlpacaCredentials, Trader
from .wake import Nudge, Session, WakeBatch


class Clock(Protocol):
    def now(self) -> datetime:
        """The current time, timezone-aware."""
        ...


class TraderRepository(Protocol):
    def add(self, trader: Trader) -> None:
        """Store a new Trader. Raises TraderAlreadyExists if its ID is taken."""
        ...

    def get(self, trader_id: str) -> Trader | None: ...

    def list(self) -> list[Trader]: ...

    def set_paused(self, trader_id: str, paused: bool) -> None: ...


class NudgeRepository(Protocol):
    def add(self, nudge: Nudge) -> None: ...


class AlarmRepository(Protocol):
    def add(self, alarm: Alarm) -> None: ...

    def get(self, trader_id: str, alarm_id: str) -> Alarm | None:
        """The Alarm, only if it belongs to that Trader."""
        ...

    def list_active(self, trader_id: str) -> list[Alarm]:
        """A Trader's active Alarms: time Alarms soonest first, then price
        Alarms oldest first."""
        ...

    def active_price_alarms(self, trader_id: str) -> list[Alarm]:
        """A Trader's active price Alarms, oldest first."""
        ...

    def advance_checkpoint(self, trader_id: str, alarm_id: str, checkpoint: datetime) -> None:
        """Move an active price Alarm's Checkpoint forward to `checkpoint`.
        A Checkpoint never moves back."""
        ...

    def cancel(self, trader_id: str, alarm_id: str) -> bool:
        """Cancel the Trader's Alarm if it is still active; False otherwise."""
        ...

    def due(self, now: datetime) -> list[Alarm]:
        """Every Trader's active time Alarms due at `now` or earlier, soonest first."""
        ...

    def next_fire_at(self) -> datetime | None:
        """When the soonest active time Alarm is due, if any."""
        ...

    def fire(self, firing: Firing) -> bool:
        """In one transaction, mark the Firing's Alarm fired and store the
        Firing as pending. False, storing nothing, if the Alarm is no longer active."""
        ...


class SessionRepository(Protocol):
    def traders_with_pending(self) -> list[str]:
        """IDs of the Traders that are not paused and have Nudges or Firings no
        session has taken yet, the one waiting longest first."""
        ...

    def start_wake(self, session: Session) -> WakeBatch:
        """Store a new running Wake session and, in the same transaction, take
        every pending Nudge and Firing of its Trader as its batch."""
        ...

    def finish(self, session: Session) -> None:
        """Record a session's outcome, final reply, error and end time."""
        ...

    def get(self, session_id: str) -> Session | None: ...

    def list_for_trader(self, trader_id: str) -> list[Session]:
        """A Trader's sessions, oldest first."""
        ...

    def running_for(self, trader_id: str) -> Session | None: ...

    def count_running(self) -> int:
        """How many sessions are running, across all Traders."""
        ...

    def fail_all_running(self, error: str, ended_at: datetime) -> list[Session]:
        """Mark every running session failed (left over from a stopped server)."""
        ...


class Store(Protocol):
    @property
    def traders(self) -> TraderRepository: ...

    @property
    def nudges(self) -> NudgeRepository: ...

    @property
    def alarms(self) -> AlarmRepository: ...

    @property
    def sessions(self) -> SessionRepository: ...


class Harness(Protocol):
    """Runs one session of a Trader to its end.

    The adapter stops a session that runs past `request.timeout` and reports it
    as timed out. It reports a session that crashes as failed, with whatever
    output it has, rather than raising.
    """

    def run(self, request: HarnessRequest) -> HarnessResult: ...


class SecretStore(Protocol):
    """Holds Trader credentials outside every Trader's folder."""

    def save_alpaca(self, trader_id: str, credentials: AlpacaCredentials) -> None: ...

    def load_alpaca(self, trader_id: str) -> AlpacaCredentials | None: ...

    def delete_alpaca(self, trader_id: str) -> None: ...


class Broker(Protocol):
    """A Trader's brokerage account, reached with that Trader's own credentials.

    Each call may raise if the broker cannot be reached or refuses the keys.
    """

    def account(self, credentials: AlpacaCredentials) -> Account: ...

    def positions(self, credentials: AlpacaCredentials) -> list[Position]:
        """The open positions, by symbol."""
        ...

    def orders(
        self, credentials: AlpacaCredentials, start: datetime, end: datetime
    ) -> list[Order]:
        """Every order created at `start` or later and before `end`, oldest first,
        whatever its status."""
        ...


class MarketData(Protocol):
    """Prices and the market calendar, reached with one Trader's own credentials.

    Each call may raise if the provider cannot be reached or refuses the keys.
    """

    def bars(
        self, credentials: AlpacaCredentials, symbol: str, start: datetime, end: datetime
    ) -> list[Bar]:
        """The symbol's 5-minute bars that start at `start` or later and before
        `end`, oldest first. The last one may still be in progress."""
        ...

    def calendar(self, credentials: AlpacaCredentials, start: date, end: date) -> list[MarketDay]:
        """The trading days from `start` to `end`, both included, oldest first."""
        ...
