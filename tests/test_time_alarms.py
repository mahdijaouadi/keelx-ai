from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from keelx.domain.alarm import AlarmNotFound, InvalidAlarm
from keelx.domain.harness import HarnessRequest
from keelx.domain.trader import AlpacaCredentials, TraderNotFound

from .conftest import World


def make_trader(world: World, trader_id: str = "swing") -> None:
    world.core.traders.create_trader(trader_id, AlpacaCredentials("K", "S"))


def at(hour: int, minute: int = 0) -> datetime:
    """A time on the FakeClock's day (2026-01-05, which starts at 14:30 UTC)."""
    return datetime(2026, 1, 5, hour, minute, tzinfo=timezone.utc)


def test_a_time_alarm_fires_at_its_exact_time_and_wakes_its_trader(world: World) -> None:
    make_trader(world)
    alarm = world.core.alarms.set_time_alarm("swing", at(15, 30))

    world.clock.advance(timedelta(minutes=59))
    world.core.scheduler.fire_due()
    world.core.runner.run_until_idle()
    assert world.harness.requests == []

    world.clock.advance(timedelta(minutes=1))
    world.core.scheduler.fire_due()
    world.core.runner.run_until_idle()

    [request] = world.harness.requests
    assert alarm.id in request.input_message
    assert "fired 2026-01-05 15:30 UTC" in request.input_message
    [session] = world.core.sessions.list_for_trader("swing")
    assert len(session.firing_ids) == 1
    assert session.nudge_ids == ()


def fire_and_run(world: World) -> None:
    world.core.scheduler.fire_due()
    world.core.runner.run_until_idle()


def test_a_fired_alarm_never_fires_again(world: World) -> None:
    make_trader(world)
    alarm = world.core.alarms.set_time_alarm("swing", at(15))

    world.clock.advance(timedelta(hours=1))
    fire_and_run(world)
    world.clock.advance(timedelta(days=2))
    fire_and_run(world)
    world.restart()
    fire_and_run(world)

    assert len(world.harness.requests) == 1
    assert world.core.alarms.list_alarms("swing") == []
    with pytest.raises(AlarmNotFound):
        world.core.alarms.cancel_alarm("swing", alarm.id)


def test_an_alarm_whose_expiry_passed_before_it_fired_is_dropped(world: World) -> None:
    make_trader(world)
    world.core.alarms.set_time_alarm("swing", at(15), expires_at=at(15, 10))

    world.clock.advance(timedelta(minutes=45))  # 15:15: the Scheduler was not running at 15:00
    fire_and_run(world)

    assert world.harness.requests == []
    assert world.core.alarms.list_alarms("swing") == []


def test_an_alarm_with_an_expiry_fires_if_it_is_still_valid(world: World) -> None:
    make_trader(world)
    world.core.alarms.set_time_alarm("swing", at(15), expires_at=at(15, 10), note="Check NVDA")

    world.clock.advance(timedelta(minutes=35))  # 15:05
    fire_and_run(world)

    [request] = world.harness.requests
    assert "fired 2026-01-05 15:00 UTC (5 minutes ago)" in request.input_message
    assert "Check NVDA" in request.input_message


def test_a_firing_during_a_running_session_goes_into_the_next_wake(world: World) -> None:
    make_trader(world)

    def alarm_fires_meanwhile(_: HarnessRequest) -> None:
        world.clock.advance(timedelta(minutes=30))  # 15:00
        world.core.scheduler.fire_due()
        world.core.runner.run_until_idle()  # must not start a second session

    world.core.alarms.set_time_alarm("swing", at(15), note="Market check")
    world.harness.script(during=alarm_fires_meanwhile)
    nudge = world.core.nudges.nudge("swing", "Hello")
    world.core.runner.run_until_idle()

    first, second = world.harness.requests
    assert "Market check" not in first.input_message
    assert "Market check" in second.input_message
    assert "Hello" not in second.input_message
    assert world.harness.most_running_at_once == {"swing": 1}
    first_session, second_session = world.core.sessions.list_for_trader("swing")
    assert (first_session.nudge_ids, first_session.firing_ids) == ((nudge.id,), ())
    assert len(second_session.firing_ids) == 1


def test_firings_and_nudges_in_one_wake_are_listed_oldest_first(world: World) -> None:
    make_trader(world)
    world.core.alarms.set_time_alarm("swing", at(14, 45), note="Early alarm")
    world.core.alarms.set_time_alarm("swing", at(15, 15), note="Late alarm")
    world.clock.advance(timedelta(minutes=30))  # 15:00
    world.core.nudges.nudge("swing", "Middle nudge")
    world.clock.advance(timedelta(minutes=30))  # 15:30

    fire_and_run(world)

    [request] = world.harness.requests
    message = request.input_message
    assert message.index("Early alarm") < message.index("Middle nudge") < message.index("Late alarm")
    assert "fired 2026-01-05 14:45 UTC (45 minutes ago)" in message


def test_a_cancelled_alarm_never_fires(world: World) -> None:
    make_trader(world)
    keep = world.core.alarms.set_time_alarm("swing", at(16), note="Keep")
    drop = world.core.alarms.set_time_alarm("swing", at(15), note="Drop")

    assert [a.id for a in world.core.alarms.list_alarms("swing")] == [drop.id, keep.id]
    world.core.alarms.cancel_alarm("swing", drop.id)
    assert world.core.alarms.list_alarms("swing") == [keep]

    world.clock.advance(timedelta(hours=2))
    fire_and_run(world)
    [request] = world.harness.requests
    assert "Keep" in request.input_message and "Drop" not in request.input_message


def test_one_traders_alarms_are_invisible_and_untouchable_to_another(world: World) -> None:
    make_trader(world, "swing")
    make_trader(world, "intraday")
    alarm = world.core.alarms.set_time_alarm("swing", at(15))

    assert world.core.alarms.list_alarms("intraday") == []
    with pytest.raises(AlarmNotFound):
        world.core.alarms.cancel_alarm("intraday", alarm.id)

    world.clock.advance(timedelta(hours=1))
    fire_and_run(world)
    [request] = world.harness.requests
    assert request.trader_id == "swing"


def test_each_session_is_given_only_its_own_traders_alarm_endpoint(world: World) -> None:
    make_trader(world, "swing")
    make_trader(world, "intraday")
    world.core.nudges.nudge("swing", "Hello")
    world.core.nudges.nudge("intraday", "Hello")

    world.core.runner.run_until_idle()

    by_trader = {r.trader_id: r.mcp_servers for r in world.harness.requests}
    assert by_trader == {
        "swing": {"keelx": {"type": "http", "url": "http://127.0.0.1:8000/traders/swing/mcp"}},
        "intraday": {
            "keelx": {"type": "http", "url": "http://127.0.0.1:8000/traders/intraday/mcp"}
        },
    }


def test_alarms_survive_a_restart(world: World) -> None:
    make_trader(world)
    world.core.alarms.set_time_alarm("swing", at(15), note="Set before the restart")

    core = world.restart()
    world.clock.advance(timedelta(hours=1))
    core.scheduler.fire_due()
    core.runner.run_until_idle()

    [request] = world.harness.requests
    assert "Set before the restart" in request.input_message


@pytest.mark.parametrize(
    ("fire_at", "expires_at"),
    [
        (datetime(2026, 1, 5, 15, 0), None),  # no timezone
        (at(14, 30), None),  # now, not in the future
        (at(14), None),  # past
        (at(15), at(15)),  # expires as it fires
        (at(15), datetime(2026, 1, 5, 16, 0)),  # expiry with no timezone
    ],
)
def test_an_invalid_time_alarm_is_refused(
    world: World, fire_at: datetime, expires_at: datetime | None
) -> None:
    make_trader(world)
    with pytest.raises(InvalidAlarm):
        world.core.alarms.set_time_alarm("swing", fire_at, expires_at=expires_at)
    assert world.core.alarms.list_alarms("swing") == []


def test_alarms_need_a_known_trader(world: World) -> None:
    with pytest.raises(TraderNotFound):
        world.core.alarms.set_time_alarm("nobody", at(15))
    with pytest.raises(TraderNotFound):
        world.core.alarms.list_alarms("nobody")
    with pytest.raises(TraderNotFound):
        world.core.alarms.cancel_alarm("nobody", "x")
