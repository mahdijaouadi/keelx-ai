"""SQLite adapter for the Store port: one database file, rows scoped by trader_id."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, closing, contextmanager
from datetime import datetime
from pathlib import Path

from keelx.domain.trader import Trader, TraderAlreadyExists
from keelx.domain.wake import Nudge, Session

Connect = Callable[[], AbstractContextManager[sqlite3.Connection]]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS traders (
    trader_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY,
    trader_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    status TEXT NOT NULL,
    outcome TEXT,
    final_reply TEXT,
    error TEXT,
    started_at TEXT NOT NULL,
    ended_at TEXT
);
CREATE INDEX IF NOT EXISTS sessions_by_trader ON sessions (trader_id, started_at);
-- A Trader never has two sessions running at once.
CREATE UNIQUE INDEX IF NOT EXISTS one_running_session_per_trader
    ON sessions (trader_id) WHERE status = 'running';
CREATE TABLE IF NOT EXISTS nudges (
    nudge_id TEXT PRIMARY KEY,
    trader_id TEXT NOT NULL,
    message TEXT NOT NULL,
    created_at TEXT NOT NULL,
    session_id TEXT REFERENCES sessions (session_id)
);
CREATE INDEX IF NOT EXISTS nudges_by_session ON nudges (session_id, trader_id);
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
        self.nudges = SqliteNudgeRepository(self._connect)
        self.sessions = SqliteSessionRepository(self._connect)

    @classmethod
    def from_url(cls, url: str) -> SqliteStore:
        return cls(sqlite_path_from_url(url))

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        # One connection per unit of work: safe across FastAPI's worker threads.
        # Sessions finish on their own threads: wait for a busy database briefly.
        with closing(sqlite3.connect(self._path, timeout=30)) as connection, connection:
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


class SqliteNudgeRepository:
    def __init__(self, connect: Connect) -> None:
        self._connect = connect

    def add(self, nudge: Nudge) -> None:
        with self._connect() as db:
            db.execute(
                "INSERT INTO nudges (nudge_id, trader_id, message, created_at) VALUES (?, ?, ?, ?)",
                (nudge.id, nudge.trader_id, nudge.message, nudge.created_at.isoformat()),
            )

    def traders_with_pending(self) -> list[str]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT DISTINCT trader_id FROM nudges WHERE session_id IS NULL ORDER BY trader_id"
            ).fetchall()
        return [trader_id for (trader_id,) in rows]


_SESSION_COLUMNS = (
    "session_id, trader_id, kind, status, outcome, final_reply, error, started_at, ended_at"
)


class SqliteSessionRepository:
    def __init__(self, connect: Connect) -> None:
        self._connect = connect

    def start_wake(self, session: Session) -> tuple[Nudge, ...]:
        with self._connect() as db:
            db.execute(
                f"INSERT INTO sessions ({_SESSION_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    session.id, session.trader_id, session.kind, session.status,
                    session.outcome, session.final_reply, session.error,
                    session.started_at.isoformat(), _iso(session.ended_at),
                ),
            )
            db.execute(
                "UPDATE nudges SET session_id = ? WHERE trader_id = ? AND session_id IS NULL",
                (session.id, session.trader_id),
            )
            rows = db.execute(
                "SELECT nudge_id, trader_id, message, created_at FROM nudges "
                "WHERE session_id = ? ORDER BY created_at, rowid",
                (session.id,),
            ).fetchall()
        return tuple(
            Nudge(id=nudge_id, trader_id=trader_id, message=message,
                  created_at=datetime.fromisoformat(created_at))
            for nudge_id, trader_id, message, created_at in rows
        )

    def finish(self, session: Session) -> None:
        with self._connect() as db:
            db.execute(
                "UPDATE sessions SET status = ?, outcome = ?, final_reply = ?, error = ?, "
                "ended_at = ? WHERE session_id = ?",
                (
                    session.status, session.outcome, session.final_reply, session.error,
                    _iso(session.ended_at), session.id,
                ),
            )

    def get(self, session_id: str) -> Session | None:
        found = self._select("WHERE session_id = ?", (session_id,))
        return found[0] if found else None

    def list_for_trader(self, trader_id: str) -> list[Session]:
        return self._select("WHERE trader_id = ? ORDER BY started_at, rowid", (trader_id,))

    def running_for(self, trader_id: str) -> Session | None:
        found = self._select("WHERE trader_id = ? AND status = 'running'", (trader_id,))
        return found[0] if found else None

    def fail_all_running(self, error: str, ended_at: datetime) -> list[Session]:
        with self._connect() as db:
            ids = [
                session_id
                for (session_id,) in db.execute(
                    "SELECT session_id FROM sessions WHERE status = 'running'"
                ).fetchall()
            ]
            db.execute(
                "UPDATE sessions SET status = 'finished', outcome = 'failed', error = ?, "
                "ended_at = ? WHERE status = 'running'",
                (error, ended_at.isoformat()),
            )
        return [s for s in (self.get(i) for i in ids) if s is not None]

    def _select(self, where: str, params: tuple[str, ...]) -> list[Session]:
        with self._connect() as db:
            rows = db.execute(f"SELECT {_SESSION_COLUMNS} FROM sessions {where}", params).fetchall()
            nudges: dict[str, list[str]] = {}
            for row in rows:
                nudges[row[0]] = [
                    nudge_id
                    for (nudge_id,) in db.execute(
                        "SELECT nudge_id FROM nudges WHERE session_id = ? "
                        "ORDER BY created_at, rowid",
                        (row[0],),
                    ).fetchall()
                ]
        return [
            Session(
                id=session_id, trader_id=trader_id, kind=kind, status=status,
                outcome=outcome, final_reply=final_reply, error=error,
                started_at=datetime.fromisoformat(started_at),
                ended_at=datetime.fromisoformat(ended_at) if ended_at else None,
                nudge_ids=tuple(nudges[session_id]),
            )
            for (session_id, trader_id, kind, status, outcome, final_reply, error,
                 started_at, ended_at) in rows
        ]


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None
