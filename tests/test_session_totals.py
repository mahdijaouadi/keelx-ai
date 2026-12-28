"""Each Session record holds its totals: duration, tokens, turns, tool calls,
skills used and trades."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient

from keelx.adapters.inbound.web.app import create_app
from keelx.domain.broker import Order
from keelx.domain.harness import HarnessRequest
from keelx.domain.trader import AlpacaCredentials
from keelx.domain.transcript import Message, ToolCall, ToolResult, Usage
from keelx.domain.wake import SessionTotals

from .conftest import World


def make_trader(world: World, trader_id: str = "swing", api_key: str = "K") -> None:
    world.core.traders.create_trader(trader_id, AlpacaCredentials(api_key, "S"))


def order(order_id: str, created_at: datetime) -> Order:
    return Order(
        id=order_id,
        symbol="AAPL",
        side="buy",
        type="market",
        status="filled",
        created_at=created_at,
        qty=Decimal(1),
    )


# Three assistant turns: text and two tool calls, then a skill, then the reply.
EVENTS = (
    Message("assistant", "Let me look around."),
    ToolCall("t1", "Read", {"file_path": "notes.md"}),
    ToolCall("t2", "mcp__alpaca__place_order", {"symbol": "AAPL"}),
    ToolResult("t1", "# Notes"),
    ToolResult("t2", "ok"),
    ToolCall("t3", "Skill", {"skill": "breakout"}, skill="breakout"),
    ToolResult("t3", "loaded"),
    Message("assistant", "Bought one AAPL."),
)


def test_a_wake_session_records_its_totals(world: World) -> None:
    make_trader(world)
    start = world.clock.now()
    world.broker.script(
        "K",
        orders=[
            order("before", start - timedelta(minutes=1)),
            order("during-1", start + timedelta(minutes=2)),
            order("during-2", start + timedelta(minutes=9)),
            order("after", start + timedelta(minutes=11)),
        ],
    )

    def take_ten_minutes(_: HarnessRequest) -> None:
        world.clock.advance(timedelta(minutes=10))

    world.harness.script(
        "Bought one AAPL.",
        events=EVENTS,
        usage=Usage(
            input_tokens=12, output_tokens=345, cache_write_tokens=6789, cache_read_tokens=10111
        ),
        during=take_ten_minutes,
    )

    world.core.nudges.nudge("swing", "Trade?")
    world.core.runner.run_until_idle()

    [session] = world.core.sessions.list_for_trader("swing")
    assert session.duration == timedelta(minutes=10)
    assert session.totals == SessionTotals(
        input_tokens=12,
        output_tokens=345,
        cache_write_tokens=6789,
        cache_read_tokens=10111,
        turns=3,
        tool_calls=3,
        skills=("breakout",),
        trades=2,
    )


def test_totals_survive_a_restart(world: World) -> None:
    make_trader(world)
    world.harness.script(events=EVENTS)
    world.core.nudges.nudge("swing", "Trade?")
    world.core.runner.run_until_idle()

    [before] = world.core.sessions.list_for_trader("swing")
    [after] = world.restart().sessions.list_for_trader("swing")

    assert after.totals == before.totals
    assert after.totals is not None and after.totals.tool_calls == 3


def test_trades_are_unknown_when_the_broker_cannot_be_reached(world: World) -> None:
    make_trader(world)
    world.core.nudges.nudge("swing", "Trade?")
    world.broker.error = ConnectionError("down")

    world.core.runner.run_until_idle()

    [session] = world.core.sessions.list_for_trader("swing")
    assert session.outcome == "succeeded"
    assert session.totals is not None
    assert session.totals.trades is None
    assert session.totals.input_tokens == 100


def test_a_session_whose_harness_crashed_still_has_totals(world: World) -> None:
    make_trader(world)
    world.harness.script(raises=RuntimeError("boom"))
    world.core.nudges.nudge("swing", "Trade?")

    world.core.runner.run_until_idle()

    [session] = world.core.sessions.list_for_trader("swing")
    assert session.outcome == "failed"
    assert session.totals == SessionTotals(trades=0)


def test_a_dream_records_its_totals(world: World) -> None:
    make_trader(world)
    world.harness.script(events=EVENTS, usage=Usage(input_tokens=7, output_tokens=8))
    dream = world.core.dreams.request("swing")

    world.core.runner.run_until_idle()

    session = world.core.sessions.get(dream.id)
    assert session.totals == SessionTotals(
        input_tokens=7, output_tokens=8, turns=3, tool_calls=3, skills=("breakout",), trades=0
    )


def test_skills_are_listed_once_each_in_first_use_order(world: World) -> None:
    make_trader(world)
    world.harness.script(
        events=(
            ToolCall("a", "Skill", {"skill": "scan"}, skill="scan"),
            ToolResult("a", ""),
            ToolCall("b", "Skill", {"skill": "breakout"}, skill="breakout"),
            ToolResult("b", ""),
            ToolCall("c", "Skill", {"skill": "scan"}, skill="scan"),
        )
    )
    world.core.nudges.nudge("swing", "Trade?")
    world.core.runner.run_until_idle()

    [session] = world.core.sessions.list_for_trader("swing")
    assert session.totals is not None
    assert session.totals.skills == ("scan", "breakout")
    assert session.totals.tool_calls == 3
    assert session.totals.turns == 3


def test_the_sessions_api_returns_the_totals(world: World) -> None:
    make_trader(world)
    world.broker.script("K", orders=[order("o1", world.clock.now() + timedelta(seconds=30))])

    def take_ninety_seconds(_: HarnessRequest) -> None:
        world.clock.advance(timedelta(seconds=90))

    world.harness.script(
        events=EVENTS,
        usage=Usage(input_tokens=1, output_tokens=2, cache_write_tokens=3, cache_read_tokens=4),
        during=take_ninety_seconds,
    )

    with TestClient(create_app(lambda: world.core), base_url="http://127.0.0.1:8000") as client:
        # The test drives the runner itself, on its own thread.
        world.core.runner.stop()
        world.core.nudges.nudge("swing", "Trade?")
        world.core.runner.run_until_idle()
        [listed] = client.get("/traders/swing/sessions").json()
        one = client.get(f"/sessions/{listed['id']}").json()

    expected = {
        "duration_seconds": 90.0,
        "input_tokens": 1,
        "output_tokens": 2,
        "cache_write_tokens": 3,
        "cache_read_tokens": 4,
        "turns": 3,
        "tool_calls": 3,
        "skills": ["breakout"],
        "trades": 1,
    }
    assert listed["totals"] == expected
    assert one["totals"] == expected


def test_sessions_stored_before_totals_existed_have_none(world: World) -> None:
    database = world.settings.data_dir / "older.db"
    with closing(sqlite3.connect(database)) as db, db:
        db.executescript(
            """
            CREATE TABLE traders (
                trader_id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
                paused INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE sessions (
                session_id TEXT PRIMARY KEY, trader_id TEXT NOT NULL, kind TEXT NOT NULL,
                status TEXT NOT NULL, outcome TEXT, final_reply TEXT, error TEXT,
                started_at TEXT NOT NULL, ended_at TEXT
            );
            INSERT INTO traders VALUES ('swing', '2026-01-02T15:00:00+00:00', 0);
            INSERT INTO sessions VALUES ('old', 'swing', 'wake', 'finished', 'succeeded',
                'Done.', NULL, '2026-01-02T15:00:00+00:00', '2026-01-02T15:05:00+00:00');
            """
        )
    world.settings = replace(world.settings, database_url="sqlite:///" + database.as_posix())
    core = world.restart()

    old = core.sessions.get("old")
    assert old.duration == timedelta(minutes=5)
    assert old.totals is None

    core.nudges.nudge("swing", "Trade?")
    core.runner.run_until_idle()
    new = core.sessions.list_for_trader("swing")[-1]
    assert new.totals is not None and new.totals.input_tokens == 100


def test_a_session_still_finishes_when_its_traders_keys_cannot_be_read(world: World) -> None:
    make_trader(world)
    (world.settings.secrets_dir / "swing" / "alpaca.json").write_text("not json", encoding="utf-8")
    world.core.nudges.nudge("swing", "Trade?")

    world.core.runner.run_until_idle()

    [session] = world.core.sessions.list_for_trader("swing")
    assert session.status == "finished"
    assert session.totals is not None and session.totals.trades is None


def test_a_dream_that_could_not_be_prepared_still_has_totals(world: World) -> None:
    make_trader(world)
    # Its wiki cannot be copied aside: a file stands where the copy goes.
    world.settings.backups_dir.mkdir(parents=True, exist_ok=True)
    (world.settings.backups_dir / "swing").write_text("in the way", encoding="utf-8")
    dream = world.core.dreams.request("swing")

    world.core.runner.run_until_idle()

    session = world.core.sessions.get(dream.id)
    assert session.outcome == "failed"
    assert world.harness.requests == []
    assert session.totals == SessionTotals(trades=0)
