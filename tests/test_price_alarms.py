from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from keelx.domain.alarm import InvalidAlarm
from keelx.domain.market import MarketDay
from keelx.domain.trader import AlpacaCredentials

from .conftest import World
from .fakes import regular_day


def make_trader(world: World, trader_id: str = "swing") -> None:
    world.core.traders.create_trader(trader_id, AlpacaCredentials(f"key-{trader_id}", "S"))


def at(hour: int, minute: int = 0, day: int = 5) -> datetime:
    """A time in January 2026. The FakeClock starts at the open of Monday the 5th, 14:30 UTC."""
    return datetime(2026, 1, day, hour, minute, tzinfo=UTC)


def check_prices_every(world: World, trader_id: str, minutes: int) -> None:
    config = world.core.traders.folder_of(trader_id) / "trader.toml"
    text = config.read_text(encoding="utf-8")
    config.write_text(
        text.replace(
            "price_check_interval_minutes = 180", f"price_check_interval_minutes = {minutes}"
        ),
        encoding="utf-8",
    )


def ticks_of(world: World, trader_id: str = "swing") -> list[datetime]:
    """When the Watcher fetched bars for that Trader."""
    return [c.end for c in world.market_data.bars_calls if c.api_key == f"key-{trader_id}"]


def tick_and_run(world: World) -> None:
    world.core.watcher.tick_due()
    world.core.runner.run_until_idle()


def test_a_cross_that_reverses_before_the_next_tick_still_fires_with_the_crossing_bars_time(
    world: World,
) -> None:
    make_trader(world)  # checks prices every 180 minutes
    alarm = world.core.alarms.set_price_alarm(
        "swing", "AAPL", Decimal("200"), "up", note="Breakout"
    )
    tick_and_run(world)  # 14:30

    world.market_data.script_bar("AAPL", at(15, 0), high="199.50", low="198")
    world.market_data.script_bar("AAPL", at(15, 5), high="200.40", low="199")  # crosses
    world.market_data.script_bar("AAPL", at(15, 10), high="199.80", low="198")  # back below
    world.clock.advance(timedelta(hours=3))  # 17:30
    tick_and_run(world)

    [request] = world.harness.requests
    message = request.input_message
    assert f"price Alarm {alarm.id}" in message
    assert "AAPL" in message and "Breakout" in message
    assert "fired 2026-01-05 15:05 UTC (2 hours ago)" in message


def test_no_ticks_happen_outside_market_hours(world: World) -> None:
    world.market_data.days = [
        regular_day(date(2026, 1, 5)),
        # The 6th is a holiday; the 7th closes early.
        MarketDay(date(2026, 1, 7), open=at(14, 30, day=7), close=at(18, 0, day=7)),
    ]
    make_trader(world)
    check_prices_every(world, "swing", 5)
    world.core.alarms.set_price_alarm("swing", "AAPL", Decimal("200"), "up")

    for moment in [
        at(14, 30),  # the open: ticks
        at(21, 0),  # the close
        at(23, 0),
        at(15, 0, day=6),  # holiday
        at(14, 25, day=7),  # before the open
        at(14, 30, day=7),  # the open: ticks
        at(18, 0, day=7),  # early close
        at(19, 0, day=7),
        at(15, 0, day=10),  # Saturday
    ]:
        world.clock.advance(moment - world.clock.now())
        world.core.watcher.tick_due()

    assert ticks_of(world) == [at(14, 30), at(14, 30, day=7)]


def test_each_traders_tick_interval_follows_its_own_config(world: World) -> None:
    make_trader(world, "swing")  # the template's 180 minutes
    make_trader(world, "intraday")
    check_prices_every(world, "intraday", 5)
    world.core.alarms.set_price_alarm("swing", "AAPL", Decimal("200"), "up")
    world.core.alarms.set_price_alarm("intraday", "TSLA", Decimal("500"), "up")

    for _ in range(4 * 60):  # 14:30 to 18:29, looking every minute
        world.core.watcher.tick_due()
        world.clock.advance(timedelta(minutes=1))

    assert ticks_of(world, "swing") == [at(14, 30), at(17, 30)]
    assert ticks_of(world, "intraday") == [at(14, 30) + timedelta(minutes=5 * i) for i in range(48)]


def test_an_edited_interval_takes_effect_without_a_restart(world: World) -> None:
    make_trader(world)
    world.core.alarms.set_price_alarm("swing", "AAPL", Decimal("200"), "up")
    world.core.watcher.tick_due()  # 14:30

    check_prices_every(world, "swing", 15)
    world.clock.advance(timedelta(minutes=15))
    world.core.watcher.tick_due()

    assert ticks_of(world) == [at(14, 30), at(14, 45)]


def test_a_price_alarm_fires_at_most_once(world: World) -> None:
    make_trader(world)
    check_prices_every(world, "swing", 5)
    alarm = world.core.alarms.set_price_alarm("swing", "AAPL", Decimal("180"), "down")
    for minute in range(0, 30, 5):  # every bar from 14:30 to 14:55 reaches the level
        world.market_data.script_bar("AAPL", at(14, 30 + minute), high="181", low="179")

    for _ in range(6):
        world.clock.advance(timedelta(minutes=5))
        tick_and_run(world)
    world.restart()
    world.clock.advance(timedelta(minutes=5))
    tick_and_run(world)

    [request] = world.harness.requests
    assert request.input_message.count(alarm.id) == 1
    assert "fired 2026-01-05 14:30 UTC" in request.input_message
    assert world.core.alarms.list_alarms("swing") == []


def test_checkpoints_advance_so_the_same_bars_are_not_rescanned(world: World) -> None:
    make_trader(world)
    check_prices_every(world, "swing", 5)
    world.clock.advance(timedelta(minutes=2))  # 14:32
    alarm = world.core.alarms.set_price_alarm("swing", "AAPL", Decimal("200"), "up")
    for minute in (35, 40, 45):
        world.market_data.script_bar("AAPL", at(14, minute), high="199", low="198")

    world.core.watcher.tick_due()  # 14:32: no bar since the Alarm was set yet
    world.clock.advance(timedelta(minutes=10))
    world.core.watcher.tick_due()  # 14:42: the 14:35 bar and the 14:40 one, in progress
    world.restart()
    world.clock.advance(timedelta(minutes=8))
    world.core.watcher.tick_due()  # 14:50

    # Each scan starts at the last bar the previous one saw, which may have been in progress.
    assert [(c.start, c.end) for c in world.market_data.bars_calls] == [
        (at(14, 32), at(14, 32)),
        (at(14, 32), at(14, 42)),
        (at(14, 40), at(14, 50)),
    ]
    assert [a.id for a in world.core.alarms.list_alarms("swing")] == [alarm.id]


def test_a_cross_later_in_the_bar_in_progress_at_a_tick_is_found_on_the_next(
    world: World,
) -> None:
    make_trader(world)
    check_prices_every(world, "swing", 5)
    world.core.alarms.set_price_alarm("swing", "AAPL", Decimal("200"), "up")
    world.market_data.script_bar("AAPL", at(14, 35), high="199.50", low="199")
    world.clock.advance(timedelta(minutes=7))  # 14:37
    tick_and_run(world)

    world.market_data.bars_by_symbol["AAPL"] = []  # by 14:40 the 14:35 bar has reached 200
    world.market_data.script_bar("AAPL", at(14, 35), high="200", low="199")
    world.clock.advance(timedelta(minutes=5))
    tick_and_run(world)

    [request] = world.harness.requests
    assert "fired 2026-01-05 14:35 UTC" in request.input_message


def test_a_bar_published_late_is_still_scanned(world: World) -> None:
    make_trader(world)
    check_prices_every(world, "swing", 5)
    world.core.alarms.set_price_alarm("swing", "AAPL", Decimal("200"), "up")
    world.market_data.script_bar("AAPL", at(14, 30), high="199", low="198")
    world.clock.advance(timedelta(minutes=10))  # 14:40, the 14:35 bar not published yet
    tick_and_run(world)

    world.market_data.script_bar("AAPL", at(14, 35), high="201", low="199")
    world.clock.advance(timedelta(minutes=5))
    tick_and_run(world)

    [request] = world.harness.requests
    assert "fired 2026-01-05 14:35 UTC" in request.input_message


def test_a_price_move_before_the_alarm_was_set_never_fires_it(world: World) -> None:
    make_trader(world)
    check_prices_every(world, "swing", 5)
    world.clock.advance(timedelta(minutes=3))  # 14:33, within the 14:30 bar
    world.market_data.script_bar("AAPL", at(14, 30), high="201", low="199")
    world.core.alarms.set_price_alarm("swing", "AAPL", Decimal("200"), "up")
    world.market_data.script_bar("AAPL", at(14, 35), high="199.90", low="199")

    world.clock.advance(timedelta(minutes=7))  # 14:40
    tick_and_run(world)
    assert world.harness.requests == []

    world.market_data.script_bar("AAPL", at(14, 40), high="200.10", low="199")
    world.clock.advance(timedelta(minutes=5))
    tick_and_run(world)
    [request] = world.harness.requests
    assert "fired 2026-01-05 14:40 UTC" in request.input_message


def test_a_cancelled_price_alarm_never_fires(world: World) -> None:
    make_trader(world)
    alarm = world.core.alarms.set_price_alarm("swing", "AAPL", Decimal("200"), "up")
    world.core.alarms.cancel_alarm("swing", alarm.id)
    world.market_data.script_bar("AAPL", at(14, 30), high="250", low="199")

    world.clock.advance(timedelta(minutes=10))
    tick_and_run(world)

    assert world.harness.requests == []
    assert world.market_data.bars_calls == []


def test_a_market_data_outage_loses_no_bars(world: World) -> None:
    make_trader(world)
    check_prices_every(world, "swing", 5)
    world.core.alarms.set_price_alarm("swing", "AAPL", Decimal("200"), "up")
    tick_and_run(world)  # 14:30

    world.market_data.script_bar("AAPL", at(14, 35), high="201", low="199")
    world.market_data.error = ConnectionError("Alpaca is down")
    world.clock.advance(timedelta(minutes=10))
    tick_and_run(world)  # 14:40
    assert world.harness.requests == []

    world.market_data.error = None
    world.clock.advance(timedelta(minutes=5))
    tick_and_run(world)  # 14:45: scans from the checkpoint the outage left alone

    [request] = world.harness.requests
    assert "fired 2026-01-05 14:35 UTC" in request.input_message


def test_a_wake_lists_the_traders_active_price_alarms(world: World) -> None:
    make_trader(world)
    alarm = world.core.alarms.set_price_alarm(
        "swing", "msft", Decimal("410.25"), "down", note="Add on weakness"
    )
    world.core.nudges.nudge("swing", "Hello")
    world.core.runner.run_until_idle()

    [request] = world.harness.requests
    assert f"price Alarm {alarm.id}, when MSFT at or below 410.25" in request.input_message
    assert "Add on weakness" in request.input_message


@pytest.mark.parametrize(
    ("symbol", "level", "direction"),
    [
        ("", Decimal("10"), "up"),
        ("AAPL MSFT", Decimal("10"), "up"),
        ("AAPL", Decimal("0"), "up"),
        ("AAPL", Decimal("NaN"), "up"),
        ("AAPL", Decimal("10"), "sideways"),
    ],
)
def test_an_invalid_price_alarm_is_refused(
    world: World, symbol: str, level: Decimal, direction: str
) -> None:
    make_trader(world)
    with pytest.raises(InvalidAlarm):
        world.core.alarms.set_price_alarm(
            "swing",
            symbol,
            level,
            direction,  # type: ignore[arg-type]
        )
    assert world.core.alarms.list_alarms("swing") == []


def test_a_time_alarm_stored_before_price_alarms_existed_still_fires(world: World) -> None:
    database = world.settings.data_dir / "older.db"
    with closing(sqlite3.connect(database)) as db, db:
        db.executescript(
            """
            CREATE TABLE alarms (
                alarm_id TEXT PRIMARY KEY, trader_id TEXT NOT NULL, kind TEXT NOT NULL,
                fire_at TEXT NOT NULL, note TEXT, status TEXT NOT NULL, created_at TEXT NOT NULL
            );
            CREATE INDEX active_alarms ON alarms (status, fire_at);
            CREATE INDEX alarms_by_trader ON alarms (trader_id, status);
            INSERT INTO alarms VALUES ('old', 'swing', 'time',
                '2026-01-05T15:00:00.000000+00:00', 'Set long ago', 'active',
                '2026-01-02T15:00:00.000000+00:00');
            """
        )
    world.settings = replace(world.settings, database_url="sqlite:///" + database.as_posix())
    core = world.restart()
    make_trader(world)
    core.alarms.set_price_alarm("swing", "AAPL", Decimal("200"), "up")

    world.clock.advance(timedelta(hours=1))
    core.scheduler.fire_due()
    core.runner.run_until_idle()

    [request] = world.harness.requests
    assert "Your time Alarm old fired 2026-01-05 15:00 UTC" in request.input_message
