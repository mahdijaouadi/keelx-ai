"""The application service for Traders, behind the HTTP API."""

from __future__ import annotations

import shutil
from pathlib import Path

from keelx.domain.ports import Clock, SecretStore, Store
from keelx.domain.trader import (
    AlpacaCredentials,
    Trader,
    TraderAlreadyExists,
    TraderNotFound,
    validate_trader_id,
)

from .salient import salient_size
from .trader_folder import build_trader_folder


class TraderService:
    def __init__(
        self, *, store: Store, secrets: SecretStore, clock: Clock, traders_dir: Path
    ) -> None:
        self._store = store
        self._secrets = secrets
        self._clock = clock
        self._traders_dir = traders_dir

    def create_trader(self, trader_id: str, alpaca: AlpacaCredentials) -> Trader:
        """Create a Trader: its folder from the template, its stored record,
        and its Alpaca keys under the secrets location."""
        validate_trader_id(trader_id)
        folder = self.folder_of(trader_id)
        if self._store.traders.get(trader_id) is not None or folder.exists():
            raise TraderAlreadyExists(trader_id)

        trader = Trader(id=trader_id, created_at=self._clock.now())
        build_trader_folder(folder)
        try:
            self._secrets.save_alpaca(trader_id, alpaca)
            # The template's header is not an entry: Dreams start after it.
            self._store.dreams.set_salient_offset(trader_id, salient_size(folder))
            self._store.traders.add(trader)
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            self._secrets.delete_alpaca(trader_id)
            raise
        return trader

    def folder_of(self, trader_id: str) -> Path:
        return self._traders_dir / validate_trader_id(trader_id)

    def list_traders(self) -> list[Trader]:
        return self._store.traders.list()

    def get_trader(self, trader_id: str) -> Trader:
        trader = self._store.traders.get(trader_id)
        if trader is None:
            raise TraderNotFound(trader_id)
        return trader
