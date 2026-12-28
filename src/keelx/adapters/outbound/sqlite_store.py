"""SQLite adapter for the Store port: one database file, rows scoped by trader_id."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, closing, contextmanager
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import cast

from keelx.domain.alarm import Alarm, Firing, PriceDirection, PriceLevel
from keelx.domain.dream import DreamState
from keelx.domain.trader import Trader, TraderAlreadyExists
from keelx.domain.wake import Nudge, Session, SessionTotals, WakeBatch

Connect = Callable[[], AbstractContextManager[sqlite3.Connection]]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS traders (
    trader_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    paused INTEGER NOT NULL DEFAULT 0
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
    ended_at TEXT,
    -- Totals, set when the session finishes: input_tokens is NULL until then.
    -- skills is a JSON list; trades is NULL if the Broker could not tell.
    input_tokens INTEGER,
    output_tokens INTEGER,
    cache_write_tokens INTEGER,
    cache_read_tokens INTEGER,
    turns INTEGER,
    tool_calls INTEGER,
    skills TEXT,
    trades INTEGER
);
CREATE INDEX IF NOT EXISTS sessions_by_trader ON sessions (trader_id, started_at);
-- A Trader never has two sessions running at once.
CREATE UNIQUE INDEX IF NOT EXISTS one_running_session_per_trader
    ON sessions (trader_id) WHERE status = 'running';
-- Nor two Dreams queued.
CREATE UNIQUE INDEX IF NOT EXISTS one_queued_dream_per_trader
    ON sessions (trader_id) WHERE status = 'queued';
-- A Trader created by an older keelx has no row: its Dreams start at offset 0.
CREATE TABLE IF NOT EXISTS dream_state (
    trader_id TEXT PRIMARY KEY,
    salient_offset INTEGER NOT NULL DEFAULT 0,
    last_dream_at TEXT,
    last_slot TEXT
);
CREATE TABLE IF NOT EXISTS nudges (
    nudge_id TEXT PRIMARY KEY,
    trader_id TEXT NOT NULL,
    message TEXT NOT NULL,
    created_at TEXT NOT NULL,
    session_id TEXT REFERENCES sessions (session_id)
);
CREATE INDEX IF NOT EXISTS nudges_by_session ON nudges (session_id, trader_id);
-- Alarm and Firing times are UTC with microseconds, so they compare as text.
-- A time Alarm has fire_at; a price Alarm has symbol, level, direction and checkpoint.
CREATE TABLE IF NOT EXISTS alarms (
    alarm_id TEXT PRIMARY KEY,
    trader_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    fire_at TEXT,
    note TEXT,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    symbol TEXT,
    level TEXT,
    direction TEXT,
    checkpoint TEXT
);
CREATE INDEX IF NOT EXISTS active_alarms ON alarms (status, fire_at);
CREATE INDEX IF NOT EXISTS alarms_by_trader ON alarms (trader_id, status);
CREATE TABLE IF NOT EXISTS firings (
    firing_id TEXT PRIMARY KEY,
    trader_id TEXT NOT NULL,
    alarm_id TEXT NOT NULL REFERENCES alarms (alarm_id),
    fired_at TEXT NOT NULL,
    session_id TEXT REFERENCES sessions (session_id)
);
CREATE INDEX IF NOT EXISTS firings_by_session ON firings (session_id, trader_id);
"""


_TOTALS_COLUMN_TYPES = (
    ("input_tokens", "INTEGER"),
    ("output_tokens", "INTEGER"),
    ("cache_write_tokens", "INTEGER"),
    ("cache_read_tokens", "INTEGER"),
    ("turns", "INTEGER"),
    ("tool_calls", "INTEGER"),
    ("skills", "TEXT"),
    ("trades", "INTEGER"),
)
_TOTALS_COLUMNS = ", ".join(column for column, _ in _TOTALS_COLUMN_TYPES)


def _migrate(db: sqlite3.Connection) -> None:
    """Bring a database made by an older keelx up to the current schema."""
    session_columns = {row[1] for row in db.execute("PRAGMA table_info(sessions)")}
    if session_columns:
        for column, kind in _TOTALS_COLUMN_TYPES:
            if column not in session_columns:
                db.execute(f"ALTER TABLE sessions ADD COLUMN {column} {kind}")
    trader_columns = {row[1] for row in db.execute("PRAGMA table_info(traders)")}
    if trader_columns and "paused" not in trader_columns:
        db.execute("ALTER TABLE traders ADD COLUMN paused INTEGER NOT NULL DEFAULT 0")
    columns = {row[1] for row in db.execute("PRAGMA table_info(alarms)")}
    if columns and "checkpoint" not in columns:
        # Before price Alarms, fire_at was NOT NULL: rebuild the table without
        # that constraint, in one transaction, so a crash midway changes nothing.
        # Index names move with a renamed table, so drop them first.
        db.executescript(
            "BEGIN;"
            "DROP INDEX IF EXISTS active_alarms;"
            "DROP INDEX IF EXISTS alarms_by_trader;"
            "ALTER TABLE alarms RENAME TO alarms_before_price;"
            + _SCHEMA
            + "INSERT INTO alarms (alarm_id, trader_id, kind, fire_at, note, status, created_at) "
            "SELECT alarm_id, trader_id, kind, fire_at, note, status, created_at "
            "FROM alarms_before_price ORDER BY rowid;"
            "DROP TABLE alarms_before_price;"
            "COMMIT;"
        )


def sqlite_path_from_url(url: str) -> Path:
    """`sqlite:///relative.db`, `sqlite:////abs/path.db` or `sqlite:///C:/path.db`."""
    prefix = "sqlite:///"
    if not url.startswith(prefix) or len(url) == len(prefix):
        raise ValueError(f"Unsupported database URL {url!r}: expected sqlite:///<path>")
    return Path(url[len(prefix) :])


class SqliteStore:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._path = path
        with self._connect() as db:
            _migrate(db)
            db.executescript(_SCHEMA)
        self.traders = SqliteTraderRepository(self._connect)
        self.nudges = SqliteNudgeRepository(self._connect)
        self.alarms = SqliteAlarmRepository(self._connect)
        self.sessions = SqliteSessionRepository(self._connect)
        self.dreams = SqliteDreamRepository(self._connect, self.sessions)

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
                "SELECT trader_id, created_at, paused FROM traders WHERE trader_id = ?",
                (trader_id,),
            ).fetchone()
        return _to_trader(row) if row else None

    def list(self) -> list[Trader]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT trader_id, created_at, paused FROM traders ORDER BY trader_id"
            ).fetchall()
        return [_to_trader(row) for row in rows]

    def set_paused(self, trader_id: str, paused: bool) -> None:
        with self._connect() as db:
            db.execute(
                "UPDATE traders SET paused = ? WHERE trader_id = ?", (int(paused), trader_id)
            )


def _to_trader(row: tuple[str, str, int]) -> Trader:
    trader_id, created_at, paused = row
    return Trader(id=trader_id, created_at=datetime.fromisoformat(created_at), paused=bool(paused))


class SqliteNudgeRepository:
    def __init__(self, connect: Connect) -> None:
        self._connect = connect

    def add(self, nudge: Nudge) -> None:
        with self._connect() as db:
            db.execute(
                "INSERT INTO nudges (nudge_id, trader_id, message, created_at) VALUES (?, ?, ?, ?)",
                (nudge.id, nudge.trader_id, nudge.message, nudge.created_at.isoformat()),
            )


_ALARM_COLUMNS = (
    "alarm_id, trader_id, kind, fire_at, note, status, created_at, "
    "symbol, level, direction, checkpoint"
)
# Time Alarms soonest first, then price Alarms oldest first.
_ALARM_ORDER = "ORDER BY fire_at IS NULL, fire_at, created_at, rowid"


class SqliteAlarmRepository:
    def __init__(self, connect: Connect) -> None:
        self._connect = connect

    def add(self, alarm: Alarm) -> None:
        with self._connect() as db:
            price = alarm.price
            db.execute(
                f"INSERT INTO alarms ({_ALARM_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    alarm.id,
                    alarm.trader_id,
                    alarm.kind,
                    _utc_or_none(alarm.fire_at),
                    alarm.note,
                    alarm.status,
                    _utc(alarm.created_at),
                    price.symbol if price else None,
                    str(price.level) if price else None,
                    price.direction if price else None,
                    _utc_or_none(alarm.checkpoint),
                ),
            )

    def get(self, trader_id: str, alarm_id: str) -> Alarm | None:
        found = self._select("WHERE trader_id = ? AND alarm_id = ?", (trader_id, alarm_id))
        return found[0] if found else None

    def list_active(self, trader_id: str) -> list[Alarm]:
        return self._select(
            f"WHERE trader_id = ? AND status = 'active' {_ALARM_ORDER}", (trader_id,)
        )

    def active_price_alarms(self, trader_id: str) -> list[Alarm]:
        return self._select(
            "WHERE trader_id = ? AND status = 'active' AND kind = 'price' "
            "ORDER BY created_at, rowid",
            (trader_id,),
        )

    def advance_checkpoint(self, trader_id: str, alarm_id: str, checkpoint: datetime) -> None:
        with self._connect() as db:
            db.execute(
                "UPDATE alarms SET checkpoint = ? WHERE trader_id = ? AND alarm_id = ? "
                "AND kind = 'price' AND status = 'active' AND checkpoint < ?",
                (_utc(checkpoint), trader_id, alarm_id, _utc(checkpoint)),
            )

    def cancel(self, trader_id: str, alarm_id: str) -> bool:
        with self._connect() as db:
            changed = db.execute(
                "UPDATE alarms SET status = 'cancelled' "
                "WHERE trader_id = ? AND alarm_id = ? AND status = 'active'",
                (trader_id, alarm_id),
            ).rowcount
        return changed == 1

    def due(self, now: datetime) -> list[Alarm]:
        return self._select(
            "WHERE status = 'active' AND kind = 'time' AND fire_at <= ? ORDER BY fire_at, rowid",
            (_utc(now),),
        )

    def next_fire_at(self) -> datetime | None:
        with self._connect() as db:
            (fire_at,) = db.execute(
                "SELECT MIN(fire_at) FROM alarms WHERE status = 'active' AND kind = 'time'"
            ).fetchone()
        return datetime.fromisoformat(fire_at) if fire_at else None

    def fire(self, firing: Firing) -> bool:
        with self._connect() as db:
            changed = db.execute(
                "UPDATE alarms SET status = 'fired' "
                "WHERE trader_id = ? AND alarm_id = ? AND status = 'active'",
                (firing.trader_id, firing.alarm_id),
            ).rowcount
            if changed != 1:
                return False
            db.execute(
                "INSERT INTO firings (firing_id, trader_id, alarm_id, fired_at) "
                "VALUES (?, ?, ?, ?)",
                (firing.id, firing.trader_id, firing.alarm_id, _utc(firing.fired_at)),
            )
        return True

    def _select(self, where: str, params: tuple[str, ...]) -> list[Alarm]:
        with self._connect() as db:
            rows = db.execute(f"SELECT {_ALARM_COLUMNS} FROM alarms {where}", params).fetchall()
        return [
            Alarm(
                id=alarm_id,
                trader_id=trader_id,
                kind=kind,
                fire_at=_datetime_or_none(fire_at),
                price=_price_level(symbol, level, direction),
                checkpoint=_datetime_or_none(checkpoint),
                note=note,
                status=status,
                created_at=datetime.fromisoformat(created_at),
            )
            for (
                alarm_id,
                trader_id,
                kind,
                fire_at,
                note,
                status,
                created_at,
                symbol,
                level,
                direction,
                checkpoint,
            ) in rows
        ]


def _price_level(symbol: str | None, level: str | None, direction: str | None) -> PriceLevel | None:
    if symbol is None or level is None or direction is None:
        return None
    return PriceLevel(
        symbol=symbol, level=Decimal(level), direction=cast(PriceDirection, direction)
    )


# Every Nudge and Firing no session has taken yet, with when it arrived.
_PENDING_ITEMS = (
    "SELECT trader_id, created_at AS at FROM nudges WHERE session_id IS NULL "
    "UNION ALL SELECT trader_id, fired_at FROM firings WHERE session_id IS NULL"
)

_SESSION_COLUMNS = (
    "session_id, trader_id, kind, status, outcome, final_reply, error, started_at, ended_at"
)


class SqliteSessionRepository:
    def __init__(self, connect: Connect) -> None:
        self._connect = connect

    def traders_with_pending(self) -> list[str]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT p.trader_id, p.at FROM ("
                f"{_PENDING_ITEMS} "
                "UNION ALL SELECT trader_id, started_at FROM sessions WHERE status = 'queued'"
                ") p JOIN traders t ON t.trader_id = p.trader_id WHERE t.paused = 0"
            ).fetchall()
        # Nudge times are not stored normalized, so compare them as UTC datetimes.
        oldest: dict[str, datetime] = {}
        for trader_id, at in rows:
            moment = datetime.fromisoformat(at).astimezone(UTC)
            if trader_id not in oldest or moment < oldest[trader_id]:
                oldest[trader_id] = moment
        return sorted(oldest, key=lambda trader_id: (oldest[trader_id], trader_id))

    def oldest_pending_at(self, trader_id: str) -> datetime | None:
        with self._connect() as db:
            rows = db.execute(
                f"SELECT at FROM ({_PENDING_ITEMS}) WHERE trader_id = ?", (trader_id,)
            ).fetchall()
        return min((datetime.fromisoformat(at) for (at,) in rows), default=None)

    def start_wake(self, session: Session) -> WakeBatch | None:
        with self._connect() as db:
            # Checked in the insert itself, so a pause that commits first wins.
            inserted = db.execute(
                f"INSERT INTO sessions ({_SESSION_COLUMNS}) "
                "SELECT ?, ?, ?, ?, ?, ?, ?, ?, ? WHERE EXISTS ("
                "SELECT 1 FROM traders WHERE trader_id = ? AND paused = 0)",
                (
                    session.id,
                    session.trader_id,
                    session.kind,
                    session.status,
                    session.outcome,
                    session.final_reply,
                    session.error,
                    session.started_at.isoformat(),
                    _iso(session.ended_at),
                    session.trader_id,
                ),
            )
            if inserted.rowcount == 0:
                return None
            db.execute(
                "UPDATE nudges SET session_id = ? WHERE trader_id = ? AND session_id IS NULL",
                (session.id, session.trader_id),
            )
            db.execute(
                "UPDATE firings SET session_id = ? WHERE trader_id = ? AND session_id IS NULL",
                (session.id, session.trader_id),
            )
            nudges = db.execute(
                "SELECT nudge_id, trader_id, message, created_at FROM nudges "
                "WHERE session_id = ? ORDER BY created_at, rowid",
                (session.id,),
            ).fetchall()
            firings = db.execute(
                "SELECT f.firing_id, f.trader_id, f.alarm_id, a.kind, f.fired_at, a.note, "
                "a.symbol, a.level, a.direction "
                "FROM firings f JOIN alarms a ON a.alarm_id = f.alarm_id "
                "WHERE f.session_id = ? ORDER BY f.fired_at, f.rowid",
                (session.id,),
            ).fetchall()
        return WakeBatch(
            nudges=tuple(
                Nudge(
                    id=nudge_id,
                    trader_id=trader_id,
                    message=message,
                    created_at=datetime.fromisoformat(created_at),
                )
                for nudge_id, trader_id, message, created_at in nudges
            ),
            firings=tuple(
                Firing(
                    id=firing_id,
                    trader_id=trader_id,
                    alarm_id=alarm_id,
                    kind=kind,
                    fired_at=datetime.fromisoformat(fired_at),
                    note=note,
                    price=_price_level(symbol, level, direction),
                )
                for (
                    firing_id,
                    trader_id,
                    alarm_id,
                    kind,
                    fired_at,
                    note,
                    symbol,
                    level,
                    direction,
                ) in firings
            ),
        )

    def finish(self, session: Session) -> None:
        with self._connect() as db:
            _finish(db, session)

    def get(self, session_id: str) -> Session | None:
        found = self.select("WHERE session_id = ?", (session_id,))
        return found[0] if found else None

    def list_for_trader(self, trader_id: str) -> list[Session]:
        return self.select("WHERE trader_id = ? ORDER BY started_at, rowid", (trader_id,))

    def running_for(self, trader_id: str) -> Session | None:
        found = self.select("WHERE trader_id = ? AND status = 'running'", (trader_id,))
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

    def select(self, where: str, params: tuple[str, ...]) -> list[Session]:
        """Sessions matching a WHERE clause; for this adapter's repositories only."""
        with self._connect() as db:
            rows = db.execute(
                f"SELECT {_SESSION_COLUMNS}, {_TOTALS_COLUMNS} FROM sessions {where}", params
            ).fetchall()
            nudges: dict[str, list[str]] = {}
            firings: dict[str, list[str]] = {}
            for row in rows:
                nudges[row[0]] = [
                    nudge_id
                    for (nudge_id,) in db.execute(
                        "SELECT nudge_id FROM nudges WHERE session_id = ? "
                        "ORDER BY created_at, rowid",
                        (row[0],),
                    ).fetchall()
                ]
                firings[row[0]] = [
                    firing_id
                    for (firing_id,) in db.execute(
                        "SELECT firing_id FROM firings WHERE session_id = ? "
                        "ORDER BY fired_at, rowid",
                        (row[0],),
                    ).fetchall()
                ]
        return [
            Session(
                id=session_id,
                trader_id=trader_id,
                kind=kind,
                status=status,
                outcome=outcome,
                final_reply=final_reply,
                error=error,
                started_at=datetime.fromisoformat(started_at),
                ended_at=datetime.fromisoformat(ended_at) if ended_at else None,
                nudge_ids=tuple(nudges[session_id]),
                firing_ids=tuple(firings[session_id]),
                totals=_totals_of(totals),
            )
            for (
                session_id,
                trader_id,
                kind,
                status,
                outcome,
                final_reply,
                error,
                started_at,
                ended_at,
                *totals,
            ) in rows
        ]


def _totals_of(row: list[object]) -> SessionTotals | None:
    (
        input_tokens,
        output_tokens,
        cache_write_tokens,
        cache_read_tokens,
        turns,
        tool_calls,
        skills,
        trades,
    ) = row
    if input_tokens is None:
        return None
    return SessionTotals(
        input_tokens=cast(int, input_tokens),
        output_tokens=cast(int, output_tokens),
        cache_write_tokens=cast(int, cache_write_tokens),
        cache_read_tokens=cast(int, cache_read_tokens),
        turns=cast(int, turns),
        tool_calls=cast(int, tool_calls),
        skills=tuple(json.loads(cast(str, skills))),
        trades=cast("int | None", trades),
    )


def _totals_row(totals: SessionTotals | None) -> tuple[object, ...]:
    if totals is None:
        return (None,) * len(_TOTALS_COLUMN_TYPES)
    return (
        totals.input_tokens,
        totals.output_tokens,
        totals.cache_write_tokens,
        totals.cache_read_tokens,
        totals.turns,
        totals.tool_calls,
        json.dumps(list(totals.skills)),
        totals.trades,
    )


def _finish(db: sqlite3.Connection, session: Session) -> None:
    totals = ", ".join(f"{column} = ?" for column, _ in _TOTALS_COLUMN_TYPES)
    db.execute(
        "UPDATE sessions SET status = ?, outcome = ?, final_reply = ?, error = ?, "
        f"ended_at = ?, {totals} WHERE session_id = ?",
        (
            session.status,
            session.outcome,
            session.final_reply,
            session.error,
            _iso(session.ended_at),
            *_totals_row(session.totals),
            session.id,
        ),
    )


class SqliteDreamRepository:
    def __init__(self, connect: Connect, sessions: SqliteSessionRepository) -> None:
        self._connect = connect
        self._sessions = sessions

    def queue(self, session: Session, *, slot: datetime | None = None) -> Session:
        try:
            with self._connect() as db:
                existing = db.execute(
                    "SELECT session_id FROM sessions WHERE trader_id = ? AND status = 'queued'",
                    (session.trader_id,),
                ).fetchone()
                if existing is None:
                    db.execute(
                        f"INSERT INTO sessions ({_SESSION_COLUMNS}) "
                        "VALUES (?, ?, 'dream', 'queued', NULL, NULL, NULL, ?, NULL)",
                        (session.id, session.trader_id, session.started_at.isoformat()),
                    )
                if slot is not None:
                    _upsert_state(db, session.trader_id, "last_slot", _utc(slot))
        except sqlite3.IntegrityError:  # Another Dream was queued meanwhile: return it.
            pass
        queued = self.queued(session.trader_id)
        assert queued is not None, "a Dream was just queued"
        return queued

    def queued(self, trader_id: str) -> Session | None:
        found = self._sessions.select("WHERE trader_id = ? AND status = 'queued'", (trader_id,))
        return found[0] if found else None

    def start(self, session_id: str, started_at: datetime) -> Session | None:
        try:
            with self._connect() as db:
                changed = db.execute(
                    "UPDATE sessions SET status = 'running', started_at = ? "
                    "WHERE session_id = ? AND status = 'queued' AND EXISTS ("
                    "SELECT 1 FROM traders t WHERE t.trader_id = sessions.trader_id "
                    "AND t.paused = 0)",
                    (started_at.isoformat(), session_id),
                ).rowcount
        except sqlite3.IntegrityError:  # Its Trader is already in a session.
            return None
        return self._sessions.get(session_id) if changed == 1 else None

    def finish(self, session: Session, *, salient_offset: int | None) -> None:
        with self._connect() as db:
            _finish(db, session)
            if salient_offset is not None:
                _upsert_state(db, session.trader_id, "salient_offset", salient_offset)
                _upsert_state(db, session.trader_id, "last_dream_at", _utc(session.started_at))

    def state(self, trader_id: str) -> DreamState:
        with self._connect() as db:
            row = db.execute(
                "SELECT salient_offset, last_dream_at, last_slot FROM dream_state "
                "WHERE trader_id = ?",
                (trader_id,),
            ).fetchone()
        if row is None:
            return DreamState()
        salient_offset, last_dream_at, last_slot = row
        return DreamState(
            salient_offset=salient_offset,
            last_dream_at=_datetime_or_none(last_dream_at),
            last_slot=_datetime_or_none(last_slot),
        )

    def set_salient_offset(self, trader_id: str, salient_offset: int) -> None:
        with self._connect() as db:
            _upsert_state(db, trader_id, "salient_offset", salient_offset)

    def skip_slot(self, trader_id: str, slot: datetime) -> None:
        with self._connect() as db:
            _upsert_state(db, trader_id, "last_slot", _utc(slot))


def _upsert_state(db: sqlite3.Connection, trader_id: str, column: str, value: object) -> None:
    db.execute(
        f"INSERT INTO dream_state (trader_id, {column}) VALUES (?, ?) "
        f"ON CONFLICT (trader_id) DO UPDATE SET {column} = excluded.{column}",
        (trader_id, value),
    )


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _utc_or_none(value: datetime | None) -> str | None:
    return _utc(value) if value else None


def _datetime_or_none(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _utc(value: datetime) -> str:
    """Fixed-width UTC, so stored times order correctly as text."""
    return value.astimezone(UTC).isoformat(timespec="microseconds")
