"""Ports: the interfaces the core needs from the outside world.

The Broker and MarketData ports are added by the tickets that first use them.
"""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

from .harness import HarnessRequest, HarnessResult
from .trader import AlpacaCredentials, Trader
from .wake import Nudge, Session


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


class NudgeRepository(Protocol):
    def add(self, nudge: Nudge) -> None: ...

    def traders_with_pending(self) -> list[str]:
        """IDs of the Traders that have Nudges no session has taken yet."""
        ...


class SessionRepository(Protocol):
    def start_wake(self, session: Session) -> tuple[Nudge, ...]:
        """Store a new running Wake session and, in the same transaction, take
        every pending Nudge of its Trader as its batch, oldest first."""
        ...

    def finish(self, session: Session) -> None:
        """Record a session's outcome, final reply, error and end time."""
        ...

    def get(self, session_id: str) -> Session | None: ...

    def list_for_trader(self, trader_id: str) -> list[Session]:
        """A Trader's sessions, oldest first."""
        ...

    def running_for(self, trader_id: str) -> Session | None: ...

    def fail_all_running(self, error: str, ended_at: datetime) -> list[Session]:
        """Mark every running session failed (left over from a stopped server)."""
        ...


class Store(Protocol):
    @property
    def traders(self) -> TraderRepository: ...

    @property
    def nudges(self) -> NudgeRepository: ...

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
