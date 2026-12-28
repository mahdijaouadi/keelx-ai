"""The Trader: one autonomous trading strategy with its own folder and account."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

_TRADER_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,62}")

# Names Windows refuses as file or folder names, whatever the extension.
_WINDOWS_RESERVED = {
    "con",
    "prn",
    "aux",
    "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
}


class InvalidTraderId(ValueError):
    pass


class TraderAlreadyExists(Exception):
    def __init__(self, trader_id: str) -> None:
        super().__init__(f"Trader {trader_id!r} already exists")
        self.trader_id = trader_id


class TraderNotFound(Exception):
    def __init__(self, trader_id: str) -> None:
        super().__init__(f"Trader {trader_id!r} not found")
        self.trader_id = trader_id


def validate_trader_id(trader_id: str) -> str:
    """A Trader ID names its folder, so it must be a safe name on every OS.

    Lowercase only, so two IDs never collide on a case-insensitive file system.
    """
    if not _TRADER_ID.fullmatch(trader_id) or trader_id in _WINDOWS_RESERVED:
        raise InvalidTraderId(
            f"Invalid Trader ID {trader_id!r}: use 1-63 lowercase letters, digits, "
            "'-' or '_', starting with a letter or digit"
        )
    return trader_id


@dataclass(frozen=True)
class AlpacaCredentials:
    api_key: str
    secret_key: str

    def __repr__(self) -> str:
        return "AlpacaCredentials(<redacted>)"


@dataclass(frozen=True)
class Trader:
    """A Trader's record. Its folder is derived from the data folder, never stored,
    so the data folder can be moved as a whole.

    A paused Trader starts no session: its Nudges and Firings are held until
    it is resumed."""

    id: str
    created_at: datetime
    paused: bool = False
