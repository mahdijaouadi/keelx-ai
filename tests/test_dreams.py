from __future__ import annotations

import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from keelx.adapters.inbound.web.app import create_app
from keelx.domain.broker import Order
from keelx.domain.harness import HarnessRequest
from keelx.domain.trader import AlpacaCredentials

from .conftest import World


def make_trader(world: World, trader_id: str = "swing") -> None:
    world.core.traders.create_trader(trader_id, AlpacaCredentials("K", "S"))


def wiki_snapshot(world: World, trader_id: str = "swing") -> dict[str, bytes]:
    wiki = world.core.traders.folder_of(trader_id) / "wiki"
    return {
        path.relative_to(wiki).as_posix(): path.read_bytes()
        for path in sorted(wiki.rglob("*"))
        if path.is_file()
    }


def scribble_on_wiki(request: HarnessRequest) -> None:
    """Act like a Dream that rewrites, adds and deletes pages before it stops."""
    wiki = request.working_dir / "wiki"
    (wiki / "index.md").write_text("- [[half]]: half-written", encoding="utf-8")
    (wiki / "half.md").write_text("Half a page", encoding="utf-8")
    (wiki / "nvda.md").unlink()


def append_salient(world: World, text: str, trader_id: str = "swing") -> None:
    path = world.core.traders.folder_of(trader_id) / "salient.md"
    with path.open("a", encoding="utf-8") as file:
        file.write(text)


def test_a_manual_dream_runs_with_the_dream_instructions_and_new_salient_entries(
    world: World,
) -> None:
    make_trader(world)
    (world.core.traders.folder_of("swing") / "dream.md").write_text(
        "Build my wiki carefully.", encoding="utf-8"
    )
    append_salient(world, "\n## 2026-01-05\nNVDA gaps fade by noon.\n")

    dream = world.core.dreams.request("swing")
    world.core.runner.run_until_idle()

    [request] = world.harness.requests
    assert request.session_id == dream.id
    assert "Build my wiki carefully." in request.input_message
    assert "NVDA gaps fade by noon." in request.input_message
    # The template header of the salient log is not a new entry.
    assert "Append-only" not in request.input_message
    [session] = world.core.sessions.list_for_trader("swing")
    assert (session.id, session.kind, session.outcome) == (dream.id, "dream", "succeeded")


def test_a_successful_dream_advances_the_offset_so_the_next_sees_only_newer_entries(
    world: World,
) -> None:
    make_trader(world)
    append_salient(world, "\n## 2026-01-05\nOld lesson.\n")
    world.core.dreams.request("swing")
    world.core.runner.run_until_idle()

    append_salient(world, "\n## 2026-01-06\nNew lesson.\n")
    world.core.dreams.request("swing")
    world.core.runner.run_until_idle()

    first, second = world.harness.requests
    assert "Old lesson." in first.input_message
    assert "New lesson." in second.input_message
    assert "Old lesson." not in second.input_message


@pytest.mark.parametrize(
    "ending",
    [
        {"outcome": "failed", "error": "claude exited with code 1"},
        {"outcome": "timed_out", "error": "Stopped after the session timeout"},
        {"raises": RuntimeError("harness broke")},
    ],
)
def test_a_failed_dream_leaves_the_wiki_as_before_and_the_offset_unchanged(
    world: World, ending: dict[str, object]
) -> None:
    make_trader(world)
    wiki = world.core.traders.folder_of("swing") / "wiki"
    (wiki / "nvda.md").write_bytes("NVDA fades gaps.\r\nConfirmed — 2026-01-02.\n".encode())
    (wiki / "setups").mkdir()
    (wiki / "setups" / "gap-fade.md").write_text("Gap fade.", encoding="utf-8")
    before = wiki_snapshot(world)
    append_salient(world, "\n## 2026-01-05\nA lesson to redo.\n")

    world.harness.script(during=scribble_on_wiki, **ending)  # type: ignore[arg-type]
    failed = world.core.dreams.request("swing")
    world.core.runner.run_until_idle()

    assert wiki_snapshot(world) == before
    assert world.core.sessions.get(failed.id).outcome != "succeeded"
    world.core.dreams.request("swing")
    world.core.runner.run_until_idle()
    assert "A lesson to redo." in world.harness.requests[-1].input_message
    assert not any(world.settings.backups_dir.rglob("*.md"))


def test_a_dream_cut_off_by_a_server_stop_gets_its_wiki_restored_at_the_next_start(
    world: World,
) -> None:
    make_trader(world)
    (world.core.traders.folder_of("swing") / "wiki" / "nvda.md").write_text(
        "NVDA fades gaps.", encoding="utf-8"
    )
    before = wiki_snapshot(world)

    def scribble_then_die(request: HarnessRequest) -> None:
        scribble_on_wiki(request)
        raise KeyboardInterrupt  # The server process stops mid-Dream.

    world.harness.script(during=scribble_then_die)
    world.core.dreams.request("swing")
    with pytest.raises(KeyboardInterrupt):
        world.core.runner.run_until_idle()

    world.restart().runner.recover()

    assert wiki_snapshot(world) == before
    [dream] = world.core.sessions.list_for_trader("swing")
    assert dream.outcome == "failed"


def order(order_id: str, symbol: str, world: World, **fields: object) -> Order:
    return Order(
        id=order_id,
        symbol=symbol,
        side="buy",
        type="limit",
        status="filled",
        created_at=world.clock.now(),
        qty=Decimal(10),
        **fields,  # type: ignore[arg-type]
    )


def test_a_dream_gets_the_transcripts_and_trades_since_the_last_dream(world: World) -> None:
    make_trader(world)
    old_orders = [order("o-old", "AAPL", world)]
    world.core.nudges.nudge("swing", "Before the first Dream")
    world.core.runner.run_until_idle()
    world.clock.advance(timedelta(hours=1))
    world.core.dreams.request("swing")
    world.core.runner.run_until_idle()

    world.clock.advance(timedelta(hours=1))
    new_orders = [
        order(
            "o-new",
            "NVDA",
            world,
            filled_qty=Decimal(10),
            filled_avg_price=Decimal("130.5"),
            limit_price=Decimal("131"),
        ),
    ]
    world.broker.script("K", orders=old_orders + new_orders)
    world.core.nudges.nudge("swing", "After the first Dream")
    world.core.runner.run_until_idle()
    world.clock.advance(timedelta(hours=1))
    append_salient(world, "\n## 2026-01-05\nBought NVDA on the dip.\n")
    world.core.dreams.request("swing")
    world.core.runner.run_until_idle()

    old_wake, first_dream, new_wake, dream = world.core.sessions.list_for_trader("swing")
    request = world.harness.requests[-1]
    assert request.session_id == dream.id
    message = request.input_message
    new_transcript = world.core.transcripts.normalized_path("swing", new_wake.id)
    assert new_transcript.is_file()
    assert str(new_transcript) in message
    assert old_wake.id not in message and first_dream.id not in message
    assert "NVDA" in message and "o-new" in message and "$130.50" in message
    assert "o-old" not in message
    # The Dream reads the transcripts, and neither trades nor sets Alarms.
    assert new_transcript.parent.parent in request.readable_dirs
    assert request.mcp_servers == {}


def test_a_dream_goes_on_when_the_broker_is_unreachable(world: World) -> None:
    make_trader(world)
    world.broker.error = ConnectionError("down")

    world.core.dreams.request("swing")
    world.core.runner.run_until_idle()

    [session] = world.core.sessions.list_for_trader("swing")
    assert session.outcome == "succeeded"
    assert "Unavailable: the broker could not be reached" in world.harness.requests[0].input_message


SUNDAY_DREAM = datetime(2026, 1, 11, 23, 0, tzinfo=UTC)  # 18:00 in New York


def test_the_weekly_dream_is_queued_at_its_time_when_there_are_new_salient_entries(
    world: World,
) -> None:
    make_trader(world)
    append_salient(world, "\n## 2026-01-05\nA lesson.\n")

    world.clock.advance(SUNDAY_DREAM - world.clock.now() - timedelta(minutes=1))
    assert world.core.dreams.queue_due() == []
    world.clock.advance(timedelta(minutes=1))
    [dream] = world.core.dreams.queue_due()
    assert world.core.dreams.queue_due() == []
    world.core.runner.run_until_idle()

    [request] = world.harness.requests
    assert request.session_id == dream.id
    assert "A lesson." in request.input_message


def test_a_scheduled_dream_with_no_new_salient_entries_starts_no_session(world: World) -> None:
    make_trader(world)
    append_salient(world, "\n## 2026-01-05\nA lesson.\n")
    world.core.dreams.request("swing")
    world.core.runner.run_until_idle()
    world.harness.requests.clear()

    world.clock.advance(SUNDAY_DREAM - world.clock.now())
    assert world.core.dreams.queue_due() == []
    world.core.runner.run_until_idle()

    assert world.harness.requests == []
    # Entries added later wait for the next week's Dream.
    append_salient(world, "\n## 2026-01-12\nAnother lesson.\n")
    world.clock.advance(timedelta(days=1))
    assert world.core.dreams.queue_due() == []
    world.clock.advance(timedelta(days=6))
    assert len(world.core.dreams.queue_due()) == 1


def test_the_weekly_dream_follows_the_day_and_time_in_trader_toml(world: World) -> None:
    make_trader(world)
    toml = world.core.traders.folder_of("swing") / "trader.toml"
    toml.write_text(
        toml.read_text(encoding="utf-8")
        .replace('day = "sunday"', 'day = "wednesday"')
        .replace('time = "18:00"', 'time = "06:30"'),
        encoding="utf-8",
    )
    append_salient(world, "\n## 2026-01-05\nA lesson.\n")

    # Wednesday 2026-01-07 06:30 in New York is 11:30 UTC.
    world.clock.advance(datetime(2026, 1, 7, 11, 29, tzinfo=UTC) - world.clock.now())
    assert world.core.dreams.queue_due() == []
    world.clock.advance(timedelta(minutes=1))
    assert len(world.core.dreams.queue_due()) == 1


def test_a_weekly_dream_missed_while_keelx_was_stopped_is_queued_once_at_the_next_look(
    world: World,
) -> None:
    make_trader(world)
    append_salient(world, "\n## 2026-01-05\nA lesson.\n")

    world.clock.advance(timedelta(days=15))  # Two Dream times pass while stopped.
    assert len(world.restart().dreams.queue_due()) == 1
    world.core.runner.run_until_idle()
    assert world.core.dreams.queue_due() == []
    assert len(world.harness.requests) == 1


def test_a_manual_dream_waits_while_the_trader_is_in_a_wake(world: World) -> None:
    make_trader(world)
    queued: list[str] = []

    def request_a_dream(_: HarnessRequest) -> None:
        queued.append(world.core.dreams.request("swing").id)
        assert world.core.sessions.get(queued[0]).status == "queued"

    world.harness.script(during=request_a_dream)
    world.core.nudges.nudge("swing", "Wake up")
    world.core.runner.run_until_idle()

    wake, dream = world.core.sessions.list_for_trader("swing")
    assert (wake.kind, dream.kind, dream.id) == ("wake", "dream", queued[0])
    assert [r.session_id for r in world.harness.requests] == [wake.id, dream.id]
    assert world.harness.most_running_at_once == {"swing": 1}


def test_wakes_wait_while_a_dream_runs(world: World) -> None:
    make_trader(world)

    def nudge_meanwhile(_: HarnessRequest) -> None:
        world.clock.advance(timedelta(minutes=1))
        world.core.nudges.nudge("swing", "Sent during the Dream")
        world.core.alarms.set_time_alarm("swing", world.clock.now() + timedelta(minutes=1))
        world.clock.advance(timedelta(minutes=1))
        world.core.scheduler.fire_due()
        assert len(world.core.sessions.list_for_trader("swing")) == 1

    world.harness.script(during=nudge_meanwhile)
    world.core.dreams.request("swing")
    world.core.runner.run_until_idle()

    dream, wake = world.core.sessions.list_for_trader("swing")
    assert (dream.kind, wake.kind) == ("dream", "wake")
    assert wake.started_at >= dream.ended_at  # type: ignore[operator]
    assert len(wake.nudge_ids) == 1 and len(wake.firing_ids) == 1
    assert world.harness.most_running_at_once == {"swing": 1}


def test_a_dream_queued_before_pending_nudges_runs_first(world: World) -> None:
    make_trader(world)
    world.core.pauses.pause("swing")
    dream = world.core.dreams.request("swing")
    world.clock.advance(timedelta(minutes=1))
    world.core.nudges.nudge("swing", "After the Dream request")
    world.core.runner.run_until_idle()
    assert world.harness.requests == []  # A paused Trader dreams no more than it wakes.

    world.core.pauses.resume("swing")
    world.core.runner.run_until_idle()

    assert [r.session_id for r in world.harness.requests][0] == dream.id
    assert len(world.harness.requests) == 2


def test_a_trader_has_at_most_one_dream_queued(world: World) -> None:
    make_trader(world)
    world.core.pauses.pause("swing")

    first = world.core.dreams.request("swing")
    second = world.core.dreams.request("swing")

    assert first.id == second.id
    assert len(world.core.sessions.list_for_trader("swing")) == 1


@pytest.fixture
def client(world: World) -> Iterator[TestClient]:
    with TestClient(create_app(lambda: world.core), base_url="http://127.0.0.1:8000") as client:
        yield client


def test_queuing_a_dream_over_http_returns_202_with_its_session_id(
    world: World, client: TestClient
) -> None:
    make_trader(world)

    response = client.post("/traders/swing/dreams")

    assert response.status_code == 202
    dream_id = response.json()["id"]
    deadline = time.monotonic() + 5
    while client.get(f"/sessions/{dream_id}").json()["status"] != "finished":
        assert time.monotonic() < deadline, "the Dream never finished"
        time.sleep(0.01)
    assert client.get(f"/sessions/{dream_id}").json()["kind"] == "dream"


def test_queuing_a_dream_for_an_unknown_trader_is_not_found(client: TestClient) -> None:
    assert client.post("/traders/ghost/dreams").status_code == 404


def test_a_weekly_dream_due_while_a_dream_runs_waits_and_is_skipped_if_it_covered_everything(
    world: World,
) -> None:
    make_trader(world)
    append_salient(world, "\n## 2026-01-05\nA lesson.\n")
    world.clock.advance(SUNDAY_DREAM - world.clock.now() - timedelta(minutes=1))

    def weekly_time_comes(_: HarnessRequest) -> None:
        world.clock.advance(timedelta(minutes=1))
        assert world.core.dreams.queue_due() == []

    world.harness.script(during=weekly_time_comes)
    world.core.dreams.request("swing")
    world.core.runner.run_until_idle()
    assert world.core.dreams.queue_due() == []
    world.core.runner.run_until_idle()

    assert len(world.harness.requests) == 1
