"""SQLite adapter for the Store port: one database file, rows scoped by trader_id."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, closing, contextmanager
from datetime import datetime
from pathlib import Path

from keelx.domain.trader import Trader, TraderAlreadyExists

Connect = Callable[[], AbstractContextManager[sqlite3.Connection]]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS traders (
    trader_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL
);
"""


def sqlite_path_from_url(url: str) -> Path:
    """`sqlite:///relative.db`, `sqlite:////abs/path.db` or `sqlite:///C:/path.db`."""
    prefix = "sqlite:///"
    if not url.startswith(prefix) or len(url) == len(prefix):
        raise ValueError(f"Unsupported database URL {url!r}: expected sqlite:///<path>")
    return Path(url[len(prefix):])


class SqliteStore:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._path = path
        with self._connect() as db:
            db.executescript(_SCHEMA)
        self.traders = SqliteTraderRepository(self._connect)

    @classmethod
    def from_url(cls, url: str) -> SqliteStore:
        return cls(sqlite_path_from_url(url))

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        # One connection per unit of work: safe across FastAPI's worker threads.
        with closing(sqlite3.connect(self._path)) as connection, connection:
            yield connection


class SqliteTraderRepository:
    def __init__(self, connect: Connect) -> None:
        self._connect = connect

    def add(self, trader: Trader) -> None:
        try:
            with self._connect() as db:
                db.execute(
                    "INSERT INTO traders (trader_id, created_at) VALUES (?, ?)",
                    (trader.id, trader.created_at.isoformat()),
                )
        except sqlite3.IntegrityError:
            raise TraderAlreadyExists(trader.id) from None

    def get(self, trader_id: str) -> Trader | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT trader_id, created_at FROM traders WHERE trader_id = ?", (trader_id,)
            ).fetchone()
        return _to_trader(row) if row else None

    def list(self) -> list[Trader]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT trader_id, created_at FROM traders ORDER BY trader_id"
            ).fetchall()
        return [_to_trader(row) for row in rows]


def _to_trader(row: tuple[str, str]) -> Trader:
    trader_id, created_at = row
    return Trader(id=trader_id, created_at=datetime.fromisoformat(created_at))
