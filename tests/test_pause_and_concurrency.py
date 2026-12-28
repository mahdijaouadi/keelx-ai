from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from keelx.adapters.inbound.web.app import create_app
from keelx.domain.harness import HarnessRequest
from keelx.domain.trader import AlpacaCredentials

from .conftest import World


def make_trader(world: World, trader_id: str = "swing") -> None:
    world.core.traders.create_trader(trader_id, AlpacaCredentials("K", "S"))


def test_a_paused_trader_starts_no_session_for_a_nudge(world: World) -> None:
    make_trader(world)
    world.core.pauses.pause("swing")

    world.core.nudges.nudge("swing", "Are you there?")
    world.core.runner.run_until_idle()

    assert world.harness.requests == []
    assert world.core.sessions.list_for_trader("swing") == []


def test_resuming_delivers_held_nudges_and_firings_in_one_wake(world: World) -> None:
    make_trader(world)
    world.core.pauses.pause("swing")
    first = world.core.nudges.nudge("swing", "First while paused")
    alarm = world.core.alarms.set_time_alarm("swing", world.clock.now() + timedelta(minutes=10))
    world.clock.advance(timedelta(minutes=10))
    world.core.scheduler.fire_due()
    second = world.core.nudges.nudge("swing", "Second while paused")
    world.core.runner.run_until_idle()
    assert world.harness.requests == []

    world.core.pauses.resume("swing")
    world.core.runner.run_until_idle()

    [request] = world.harness.requests
    assert "First while paused" in request.input_message
    assert "Second while paused" in request.input_message
    assert alarm.id in request.input_message
    [session] = world.core.sessions.list_for_trader("swing")
    assert session.nudge_ids == (first.id, second.id)
    assert len(session.firing_ids) == 1


def wait_for(condition: Callable[[], bool], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timed out waiting"
        time.sleep(0.01)


def test_at_most_the_limit_of_sessions_run_at_once_and_a_waiting_trader_starts_when_a_slot_frees(
    world: World,
) -> None:
    assert world.settings.max_concurrent_sessions == 2
    for trader_id in ("a", "b", "c"):
        make_trader(world, trader_id)
    gate = threading.Semaphore(0)

    def hold(_: HarnessRequest) -> None:
        assert gate.acquire(timeout=5)

    for _ in range(3):
        world.harness.script(during=hold)

    world.core.runner.start()
    try:
        for trader_id in ("a", "b", "c"):
            world.core.nudges.nudge(trader_id, f"Hello {trader_id}")
        wait_for(lambda: world.harness.running_in_total == 2)
        time.sleep(0.1)  # Give a third session the chance to wrongly start.
        assert len(world.harness.requests) == 2

        gate.release()
        wait_for(lambda: len(world.harness.requests) == 3)
        gate.release()
        gate.release()
        wait_for(
            lambda: (
                all(
                    s.status == "finished"
                    for t in ("a", "b", "c")
                    for s in world.core.sessions.list_for_trader(t)
                )
                and world.harness.running_in_total == 0
            )
        )
    finally:
        world.core.runner.stop()

    assert world.harness.most_running_in_total == 2
    assert {r.trader_id for r in world.harness.requests} == {"a", "b", "c"}
    assert world.harness.most_running_at_once == {"a": 1, "b": 1, "c": 1}


def test_the_trader_waiting_longest_gets_the_next_free_slot(world: World) -> None:
    world.settings = replace(world.settings, max_concurrent_sessions=1)
    world.restart()
    make_trader(world, "a")
    make_trader(world, "b")

    def meanwhile(_: HarnessRequest) -> None:
        world.clock.advance(timedelta(minutes=1))
        world.core.nudges.nudge("b", "b has waited longer")
        world.clock.advance(timedelta(minutes=1))
        world.core.nudges.nudge("a", "a again")

    world.harness.script(during=meanwhile)
    world.core.nudges.nudge("a", "a first")
    world.core.runner.run_until_idle()

    assert [r.trader_id for r in world.harness.requests] == ["a", "b", "a"]


def test_a_pause_survives_a_restart(world: World) -> None:
    make_trader(world)
    world.core.pauses.pause("swing")
    world.core.nudges.nudge("swing", "Held")

    core = world.restart()
    core.runner.run_until_idle()

    assert world.harness.requests == []
    assert core.traders.get_trader("swing").paused


@pytest.fixture
def client(world: World) -> Iterator[TestClient]:
    with TestClient(create_app(lambda: world.core), base_url="http://127.0.0.1:8000") as client:
        yield client


def test_pause_and_resume_over_http(world: World, client: TestClient) -> None:
    make_trader(world)
    assert client.get("/traders/swing").json()["paused"] is False

    paused = client.post("/traders/swing/pause")
    assert paused.status_code == 200
    assert paused.json()["paused"] is True
    assert client.get("/traders/swing").json()["paused"] is True

    client.post("/traders/swing/nudges", json={"message": "Held over HTTP"})
    time.sleep(0.1)
    assert world.harness.requests == []

    resumed = client.post("/traders/swing/resume")
    assert resumed.status_code == 200
    assert resumed.json()["paused"] is False
    wait_for(lambda: len(world.harness.requests) == 1)
    assert "Held over HTTP" in world.harness.requests[0].input_message


@pytest.mark.parametrize("action", ["pause", "resume"])
def test_pausing_or_resuming_an_unknown_trader_is_not_found(
    client: TestClient, action: str
) -> None:
    assert client.post(f"/traders/ghost/{action}").status_code == 404
