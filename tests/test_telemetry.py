"""OpenTelemetry: Wake and Session spans and per-session metrics, all tagged
with trader_id and session_id. The core's telemetry is the real OpenTelemetry
adapter, exporting to in-memory readers."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.trace import StatusCode

from keelx.domain.broker import Order
from keelx.domain.harness import HarnessRequest
from keelx.domain.trader import AlpacaCredentials
from keelx.domain.transcript import Message, ToolCall, ToolResult, Usage

from .conftest import World


def make_trader(world: World, trader_id: str = "swing") -> None:
    world.core.traders.create_trader(trader_id, AlpacaCredentials("K", "S"))


def ns(moment: datetime) -> int:
    return int(moment.timestamp() * 1_000_000_000)


def spans_named(world: World, name: str) -> list[ReadableSpan]:
    return [s for s in world.spans.get_finished_spans() if s.name == name]


def metric_points(world: World) -> dict[str, list[tuple[dict[str, Any], float]]]:
    """Each metric's data points: their attributes and their value (a
    histogram's sum)."""
    data = world.metrics.get_metrics_data()
    points: dict[str, list[tuple[dict[str, Any], float]]] = {}
    assert data is not None
    for resource_metrics in data.resource_metrics:
        for scope in resource_metrics.scope_metrics:
            for metric in scope.metrics:
                for point in metric.data.data_points:
                    value = getattr(point, "sum", None)
                    if value is None:
                        value = getattr(point, "value")
                    points.setdefault(metric.name, []).append((dict(point.attributes or {}), value))
    return points


EVENTS = (
    ToolCall("t1", "mcp__alpaca__place_order", {"symbol": "AAPL"}),
    ToolResult("t1", "ok"),
    ToolCall("t2", "Skill", {"skill": "breakout"}, skill="breakout"),
    ToolResult("t2", "loaded"),
    Message("assistant", "Bought."),
)


def run_one_wake(world: World) -> str:
    """A Nudge, then 3 minutes later a Wake that runs for 4 minutes and trades once."""
    make_trader(world)
    nudged_at = world.clock.now()
    world.broker.script(
        "K",
        orders=[
            Order(id="o1", symbol="AAPL", side="buy", type="market", status="filled",
                  created_at=nudged_at + timedelta(minutes=4), qty=Decimal(1))
        ],
    )

    def take_four_minutes(_: HarnessRequest) -> None:
        world.clock.advance(timedelta(minutes=4))

    world.harness.script(
        "Bought.",
        events=EVENTS,
        usage=Usage(input_tokens=10, output_tokens=20, cache_write_tokens=30, cache_read_tokens=40),
        during=take_four_minutes,
    )
    world.core.nudges.nudge("swing", "Trade?")
    world.clock.advance(timedelta(minutes=3))
    world.core.runner.run_until_idle()
    [session] = world.core.sessions.list_for_trader("swing")
    return session.id


def test_a_wake_is_traced_as_a_wake_span_around_its_session_span(world: World) -> None:
    session_id = run_one_wake(world)
    nudged_at = datetime(2026, 1, 5, 14, 30, tzinfo=timezone.utc)

    [wake] = spans_named(world, "keelx.wake")
    [session] = spans_named(world, "keelx.session")

    assert session.parent is not None and session.parent.span_id == wake.context.span_id
    assert session.context.trace_id == wake.context.trace_id
    for span in (wake, session):
        assert span.attributes is not None
        assert span.attributes["trader_id"] == "swing"
        assert span.attributes["session_id"] == session_id
    # The Wake waited 3 minutes for its session, which ran for 4.
    assert wake.start_time == ns(nudged_at)
    assert session.start_time == ns(nudged_at + timedelta(minutes=3))
    assert session.end_time == wake.end_time == ns(nudged_at + timedelta(minutes=7))
    assert wake.attributes is not None
    assert wake.attributes["nudges"] == 1
    assert wake.attributes["firings"] == 0
    assert session.attributes is not None
    assert {k: session.attributes[k] for k in (
        "kind", "outcome", "input_tokens", "output_tokens", "cache_write_tokens",
        "cache_read_tokens", "turns", "tool_calls", "skills", "trades",
    )} == {
        "kind": "wake",
        "outcome": "succeeded",
        "input_tokens": 10,
        "output_tokens": 20,
        "cache_write_tokens": 30,
        "cache_read_tokens": 40,
        "turns": 3,
        "tool_calls": 2,
        "skills": ("breakout",),
        "trades": 1,
    }
    assert session.status.status_code == StatusCode.UNSET


def test_each_session_records_its_totals_as_metrics_tagged_with_its_ids(world: World) -> None:
    session_id = run_one_wake(world)

    points = metric_points(world)

    tags = {"trader_id": "swing", "session_id": session_id, "kind": "wake",
            "outcome": "succeeded"}
    expected = {
        "keelx.session.duration": 240.0,
        "keelx.session.input_tokens": 10,
        "keelx.session.output_tokens": 20,
        "keelx.session.cache_write_tokens": 30,
        "keelx.session.cache_read_tokens": 40,
        "keelx.session.turns": 3,
        "keelx.session.tool_calls": 2,
        "keelx.session.skills": 1,
        "keelx.session.trades": 1,
    }
    for name, value in expected.items():
        assert points[name] == [(tags, value)], name
    assert points["keelx.session.skill_uses"] == [({**tags, "skill": "breakout"}, 1)]


def test_a_dream_is_traced_as_a_session_span_alone(world: World) -> None:
    make_trader(world)
    dream = world.core.dreams.request("swing")

    world.core.runner.run_until_idle()

    assert spans_named(world, "keelx.wake") == []
    [session] = spans_named(world, "keelx.session")
    assert session.parent is None
    assert session.attributes is not None
    assert session.attributes["session_id"] == dream.id
    assert session.attributes["kind"] == "dream"
    [(tags, _)] = metric_points(world)["keelx.session.duration"]
    assert tags["session_id"] == dream.id and tags["kind"] == "dream"


def test_a_failed_session_is_traced_as_an_error(world: World) -> None:
    make_trader(world)
    world.harness.script(raises=RuntimeError("boom"))
    world.core.nudges.nudge("swing", "Trade?")

    world.core.runner.run_until_idle()

    [session] = spans_named(world, "keelx.session")
    assert session.status.status_code == StatusCode.ERROR
    assert session.status.description == "RuntimeError: boom"
    assert session.attributes is not None and session.attributes["outcome"] == "failed"
    [(tags, _)] = metric_points(world)["keelx.session.duration"]
    assert tags["outcome"] == "failed"


def test_sessions_of_different_traders_carry_their_own_ids(world: World) -> None:
    make_trader(world, "swing")
    make_trader(world, "intraday")
    world.core.nudges.nudge("swing", "A")
    world.core.nudges.nudge("intraday", "B")

    world.core.runner.run_until_idle()

    ids = {
        (s.trader_id, s.id)
        for trader in ("swing", "intraday")
        for s in world.core.sessions.list_for_trader(trader)
    }
    traced = {
        (span.attributes["trader_id"], span.attributes["session_id"])
        for span in spans_named(world, "keelx.session")
        if span.attributes is not None
    }
    measured = {
        (tags["trader_id"], tags["session_id"])
        for tags, _ in metric_points(world)["keelx.session.tool_calls"]
    }
    assert traced == measured == ids
