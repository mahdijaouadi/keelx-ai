"""The application service for pausing and resuming Traders, behind the HTTP API."""

from __future__ import annotations

from keelx.domain.ports import Store
from keelx.domain.trader import Trader

from .session_runner import SessionRunner
from .traders import TraderService


class PauseService:
    def __init__(self, *, store: Store, traders: TraderService, runner: SessionRunner) -> None:
        self._store = store
        self._traders = traders
        self._runner = runner

    def pause(self, trader_id: str) -> Trader:
        """Start no more sessions for the Trader. A running session is left to
        finish; Nudges and Firings are still recorded, and held."""
        self._traders.get_trader(trader_id)
        self._store.traders.set_paused(trader_id, True)
        return self._traders.get_trader(trader_id)

    def resume(self, trader_id: str) -> Trader:
        """Let the Trader wake again: everything held is delivered in one Wake."""
        self._traders.get_trader(trader_id)
        self._store.traders.set_paused(trader_id, False)
        self._runner.notify()
        return self._traders.get_trader(trader_id)
