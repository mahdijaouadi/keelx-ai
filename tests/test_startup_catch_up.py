"""Startup catch-up: stopping the server never loses events.

A restart is simulated with a fresh core on the same database while the
FakeClock moves forward.
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from fastapi.testclient import TestClient

from keelx.adapters.inbound.web.app import create_app
from keelx.domain.trader import AlpacaCredentials

from .conftest import World


def make_trader(world: World, trader_id: str = "swing") -> None:
    world.core.traders.create_trader(trader_id, AlpacaCredentials(f"key-{trader_id}", "S"))


def at(hour: int, minute: int = 0, day: int = 5) -> datetime:
    """A time in January 2026. The FakeClock starts at the open of Monday the 5th, 14:30 UTC."""
    return datetime(2026, 1, day, hour, minute, tzinfo=timezone.utc)


def restart_at(world: World, moment: datetime) -> None:
    world.clock.advance(moment - world.clock.now())
    world.restart()
    world.core.catch_up()
    world.core.runner.recover()  # as the runner's start does, after catch-up
    world.core.runner.run_until_idle()


def test_overdue_time_alarms_are_delivered_with_their_original_fire_times(world: World) -> None:
    make_trader(world)
    world.core.alarms.set_time_alarm("swing", at(15), note="First")
    world.core.alarms.set_time_alarm("swing", at(16, 45), note="Second")

    restart_at(world, at(10, day=6))  # the next morning

    [request] = world.harness.requests
    message = request.input_message
    assert "fired 2026-01-05 15:00 UTC" in message and "First" in message
    assert "fired 2026-01-05 16:45 UTC" in message and "Second" in message
    assert world.core.alarms.list_alarms("swing") == []


def test_a_price_cross_while_stopped_is_found_with_the_crossing_bars_time(world: World) -> None:
    make_trader(world)
    world.core.alarms.set_price_alarm("swing", "AAPL", Decimal("200"), "up", note="Breakout")
    world.market_data.script_bar("AAPL", at(15, 0), high="199.50", low="198")
    world.market_data.script_bar("AAPL", at(15, 5), high="200.40", low="199")  # crosses
    world.market_data.script_bar("AAPL", at(15, 10), high="199.80", low="198")

    restart_at(world, at(23))  # after the close: the market is shut

    [request] = world.harness.requests
    assert "fired 2026-01-05 15:05 UTC" in request.input_message
    assert world.core.alarms.list_alarms("swing") == []


def test_each_trader_receives_all_its_missed_firings_in_one_wake(world: World) -> None:
    make_trader(world, "swing")
    make_trader(world, "intraday")
    world.core.alarms.set_time_alarm("swing", at(15), note="Swing time")
    world.core.alarms.set_price_alarm("swing", "AAPL", Decimal("200"), "up", note="Swing AAPL")
    world.core.alarms.set_price_alarm("swing", "MSFT", Decimal("400"), "down", note="Swing MSFT")
    world.core.alarms.set_time_alarm("intraday", at(16), note="Intraday time")
    world.core.alarms.set_price_alarm("intraday", "TSLA", Decimal("500"), "up", note="Intraday TSLA")
    world.market_data.script_bar("AAPL", at(15, 30), high="201", low="199")
    world.market_data.script_bar("MSFT", at(17, 0), high="401", low="399")
    world.market_data.script_bar("TSLA", at(19, 0), high="505", low="499")

    restart_at(world, at(12, day=6))

    by_trader = {r.trader_id: r.input_message for r in world.harness.requests}
    assert len(world.harness.requests) == 2
    for note in ("Swing time", "Swing AAPL", "Swing MSFT"):
        assert note in by_trader["swing"]
    for note in ("Intraday time", "Intraday TSLA"):
        assert note in by_trader["intraday"]
    [swing_session] = world.core.sessions.list_for_trader("swing")
    assert len(swing_session.firing_ids) == 3
    [intraday_session] = world.core.sessions.list_for_trader("intraday")
    assert len(intraday_session.firing_ids) == 2


def test_no_overdue_alarm_is_dropped_however_long_the_server_was_stopped(world: World) -> None:
    make_trader(world)
    times = [at(15) + timedelta(hours=7 * i) for i in range(10)]
    for moment in times:
        world.core.alarms.set_time_alarm("swing", moment)

    restart_at(world, at(12, day=28))  # over three weeks later

    [request] = world.harness.requests
    for moment in times:
        assert f"fired {moment:%Y-%m-%d %H:%M} UTC" in request.input_message
    assert world.core.alarms.list_alarms("swing") == []


def test_a_market_data_outage_at_startup_delays_neither_alarms_nor_the_next_scan(
    world: World,
) -> None:
    make_trader(world)  # checks prices every 180 minutes
    world.core.alarms.set_time_alarm("swing", at(15), note="On time")
    world.core.alarms.set_price_alarm("swing", "AAPL", Decimal("200"), "up", note="Later")
    world.core.nudges.nudge("swing", "Sent before the stop")
    world.market_data.script_bar("AAPL", at(15, 30), high="201", low="199")
    world.market_data.error = ConnectionError("Alpaca is down")

    restart_at(world, at(15, day=6))  # restarted during market hours

    [request] = world.harness.requests
    assert "On time" in request.input_message
    assert "Sent before the stop" in request.input_message
    # The price Alarm keeps its Checkpoint, and the first tick after the outage
    # scans again at once instead of an interval later.
    world.market_data.error = None
    world.clock.advance(timedelta(minutes=1))
    world.core.watcher.tick_due()
    world.core.runner.run_until_idle()
    assert "fired 2026-01-05 15:30 UTC" in world.harness.requests[-1].input_message

def test_the_server_delivers_each_traders_missed_firings_in_one_wake_at_startup(
    world: World,
) -> None:
    make_trader(world)
    world.core.alarms.set_time_alarm("swing", at(15), note="Missed time")
    world.core.alarms.set_price_alarm("swing", "AAPL", Decimal("200"), "up", note="Missed cross")
    world.market_data.script_bar("AAPL", at(15, 30), high="201", low="199")
    world.clock.advance(at(23) - world.clock.now())  # stopped until after the close

    with TestClient(create_app(world.restart)):
        deadline = time.monotonic() + 5
        while not any(
            s.status == "finished" for s in world.core.sessions.list_for_trader("swing")
        ):
            assert time.monotonic() < deadline, "no Wake finished"
            time.sleep(0.01)

    [request] = world.harness.requests
    assert "fired 2026-01-05 15:00 UTC" in request.input_message
    assert "fired 2026-01-05 15:30 UTC" in request.input_message
    [session] = world.core.sessions.list_for_trader("swing")
    assert len(session.firing_ids) == 2
