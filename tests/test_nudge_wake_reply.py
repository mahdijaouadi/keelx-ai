from __future__ import annotations

from datetime import timedelta

import pytest

from keelx.domain.harness import HarnessRequest
from keelx.domain.trader import AlpacaCredentials, TraderNotFound
from keelx.domain.transcript import ToolCall
from keelx.domain.wake import NudgeMessageEmpty, SessionNotFound, SessionOutcome

from .conftest import World


def make_trader(world: World, trader_id: str = "swing") -> None:
    world.core.traders.create_trader(trader_id, AlpacaCredentials("K", "S"))


def test_a_nudge_leads_to_exactly_one_wake_containing_it(world: World) -> None:
    make_trader(world)
    world.harness.script(reply="Bought nothing today.")

    nudge = world.core.nudges.nudge("swing", "How is the market looking?")
    world.core.runner.run_until_idle()

    assert len(world.harness.requests) == 1
    request = world.harness.requests[0]
    assert "How is the market looking?" in request.input_message
    assert request.working_dir == world.core.traders.folder_of("swing")

    [session] = world.core.sessions.list_for_trader("swing")
    assert session.nudge_ids == (nudge.id,)
    assert session.status == "finished"
    assert session.outcome == "succeeded"
    assert session.final_reply == "Bought nothing today."
    assert world.core.sessions.get(session.id) == session


def test_each_session_saves_its_raw_and_normalized_transcripts(world: World) -> None:
    make_trader(world)
    world.harness.script(reply="All quiet.")

    world.core.nudges.nudge("swing", "Status?")
    world.core.runner.run_until_idle()

    [session] = world.core.sessions.list_for_trader("swing")
    folder = world.settings.logs_dir / "swing" / "sessions" / session.id
    assert (folder / "raw.log").read_text(encoding="utf-8") == (
        f"fake raw output of session {session.id}"
    )
    transcript = world.core.transcripts.load("swing", session.id)
    assert "Status?" in transcript.input
    assert transcript.final_reply == "All quiet."
    assert transcript.usage.input_tokens == 100


def test_nudges_sent_during_a_session_arrive_together_in_the_next_wake(world: World) -> None:
    make_trader(world)
    late: list[str] = []

    def nudge_twice_meanwhile(_: HarnessRequest) -> None:
        world.clock.advance(timedelta(minutes=5))
        late.append(world.core.nudges.nudge("swing", "Second thought").id)
        world.clock.advance(timedelta(minutes=5))
        late.append(world.core.nudges.nudge("swing", "Third thought").id)
        world.core.runner.run_until_idle()  # must not start a second session

    world.harness.script("First reply", during=nudge_twice_meanwhile)
    first = world.core.nudges.nudge("swing", "First thought")
    world.core.runner.run_until_idle()

    first_wake, second_wake = world.harness.requests
    assert "First thought" in first_wake.input_message
    assert "Second thought" not in first_wake.input_message
    assert "Second thought" in second_wake.input_message
    assert "Third thought" in second_wake.input_message
    assert "First thought" not in second_wake.input_message
    assert world.harness.most_running_at_once == {"swing": 1}

    sessions = world.core.sessions.list_for_trader("swing")
    assert [s.nudge_ids for s in sessions] == [(first.id,), tuple(late)]


def test_the_wake_reason_gives_each_nudge_its_time_and_age(world: World) -> None:
    make_trader(world)
    world.core.nudges.nudge("swing", "Check AAPL")
    world.clock.advance(timedelta(minutes=7))

    world.core.runner.run_until_idle()

    message = world.harness.requests[0].input_message
    assert "2026-01-05 14:30 UTC" in message
    assert "7 minutes ago" in message
    assert "Check AAPL" in message


def test_the_wake_input_holds_the_persona_and_the_notes(world: World) -> None:
    make_trader(world)
    folder = world.core.traders.folder_of("swing")
    (folder / "persona.md").write_text("I am a patient swing trader.", encoding="utf-8")
    (folder / "notes.md").write_text("Watching NVDA for a pullback.", encoding="utf-8")

    world.core.nudges.nudge("swing", "Hello")
    world.core.runner.run_until_idle()

    message = world.harness.requests[0].input_message
    assert (
        message.index("I am a patient swing trader.")
        < message.index("Watching NVDA for a pullback.")
        < message.index("Hello")
    )


def test_traders_wake_independently(world: World) -> None:
    make_trader(world, "swing")
    make_trader(world, "intraday")

    world.core.nudges.nudge("swing", "For swing")
    world.core.nudges.nudge("intraday", "For intraday")
    world.core.runner.run_until_idle()

    by_trader = {r.trader_id: r for r in world.harness.requests}
    assert set(by_trader) == {"swing", "intraday"}
    assert "For intraday" not in by_trader["swing"].input_message
    assert by_trader["intraday"].working_dir == world.core.traders.folder_of("intraday")


@pytest.mark.parametrize(
    ("outcome", "error"),
    [("failed", "harness exited with code 1"), ("timed_out", "stopped after 30 minutes")],
)
def test_a_failed_or_timed_out_session_drops_its_batch_and_records_the_failure(
    world: World, outcome: SessionOutcome, error: str
) -> None:
    make_trader(world)
    world.harness.script(None, outcome=outcome, error=error)

    world.core.nudges.nudge("swing", "Doomed")
    world.core.runner.run_until_idle()
    world.core.nudges.nudge("swing", "Fresh start")
    world.core.runner.run_until_idle()

    failed, next_one = world.core.sessions.list_for_trader("swing")
    assert (failed.status, failed.outcome, failed.error) == ("finished", outcome, error)
    assert failed.ended_at is not None
    assert "Doomed" not in world.harness.requests[1].input_message
    assert next_one.outcome == "succeeded"
    assert len(world.harness.requests) == 2


def test_a_crashing_harness_records_a_failed_session_and_frees_the_trader(world: World) -> None:
    make_trader(world)
    world.harness.script(raises=RuntimeError("claude not found"))

    world.core.nudges.nudge("swing", "Hello")
    world.core.runner.run_until_idle()

    [session] = world.core.sessions.list_for_trader("swing")
    assert session.outcome == "failed"
    assert session.error is not None and "claude not found" in session.error

    world.core.nudges.nudge("swing", "Again")
    world.core.runner.run_until_idle()
    assert [s.outcome for s in world.core.sessions.list_for_trader("swing")] == [
        "failed",
        "succeeded",
    ]


def test_the_session_timeout_comes_from_the_trader_config(world: World) -> None:
    make_trader(world)
    config = world.core.traders.folder_of("swing") / "trader.toml"
    config.write_text(
        config.read_text(encoding="utf-8").replace(
            "session_timeout_minutes = 30", "session_timeout_minutes = 12"
        ),
        encoding="utf-8",
    )

    world.core.nudges.nudge("swing", "Hello")
    world.core.runner.run_until_idle()

    assert world.harness.requests[0].timeout == timedelta(minutes=12)


def test_a_nudge_needs_a_known_trader_and_a_message(world: World) -> None:
    make_trader(world)

    with pytest.raises(TraderNotFound):
        world.core.nudges.nudge("nobody", "Hello")
    with pytest.raises(NudgeMessageEmpty):
        world.core.nudges.nudge("swing", "   ")
    with pytest.raises(TraderNotFound):
        world.core.sessions.list_for_trader("nobody")
    with pytest.raises(SessionNotFound):
        world.core.sessions.get("no-such-session")
    world.core.runner.run_until_idle()
    assert world.harness.requests == []


def test_pending_nudges_and_sessions_survive_a_restart(world: World) -> None:
    make_trader(world)
    nudge = world.core.nudges.nudge("swing", "Sent before the restart")

    core = world.restart()
    core.runner.run_until_idle()

    [session] = core.sessions.list_for_trader("swing")
    assert session.nudge_ids == (nudge.id,)
    assert world.restart().sessions.get(session.id).final_reply == "Done."


class ServerKilled(BaseException):
    """Stands in for the process dying mid-session."""


def test_a_session_cut_off_by_a_server_stop_is_recorded_failed_at_the_next_start(
    world: World,
) -> None:
    make_trader(world)

    def kill_server(_: HarnessRequest) -> None:
        world.core.nudges.nudge("swing", "Sent during the doomed session")
        raise ServerKilled

    world.harness.script(during=kill_server)
    world.core.nudges.nudge("swing", "Doomed")
    with pytest.raises(ServerKilled):
        world.core.runner.run_until_idle()

    core = world.restart()
    core.runner.recover()
    core.runner.run_until_idle()

    cut_off, next_one = core.sessions.list_for_trader("swing")
    assert (cut_off.status, cut_off.outcome) == ("finished", "failed")
    assert cut_off.error is not None and "server stopped" in cut_off.error
    assert "Sent during the doomed session" in world.harness.requests[1].input_message
    assert "Doomed" not in world.harness.requests[1].input_message
    assert next_one.outcome == "succeeded"


def test_a_session_whose_transcript_cannot_be_saved_still_finishes(world: World) -> None:
    make_trader(world)
    unserializable = ToolCall("t1", "Weird", {"value": object()})
    world.harness.script("Done anyway.", events=(unserializable,))

    world.core.nudges.nudge("swing", "Hello")
    world.core.runner.run_until_idle()

    [session] = world.core.sessions.list_for_trader("swing")
    assert (session.status, session.final_reply) == ("finished", "Done anyway.")
    world.core.nudges.nudge("swing", "Still awake?")
    world.core.runner.run_until_idle()
    assert len(world.core.sessions.list_for_trader("swing")) == 2
