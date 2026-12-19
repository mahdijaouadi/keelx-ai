"""Ports: the interfaces the core needs from the outside world.

The Broker, MarketData and Harness ports are added by the tickets that first
use them.
"""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

from .trader import AlpacaCredentials, Trader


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


class Store(Protocol):
    @property
    def traders(self) -> TraderRepository: ...


class SecretStore(Protocol):
    """Holds Trader credentials outside every Trader's folder."""

    def save_alpaca(self, trader_id: str, credentials: AlpacaCredentials) -> None: ...

    def load_alpaca(self, trader_id: str) -> AlpacaCredentials | None: ...

    def delete_alpaca(self, trader_id: str) -> None: ...
