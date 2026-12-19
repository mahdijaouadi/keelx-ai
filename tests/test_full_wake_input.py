from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from keelx.domain.broker import Account, Position
from keelx.domain.trader import AlpacaCredentials

from .conftest import World


def make_trader(world: World, trader_id: str = "swing", key: str = "K") -> None:
    world.core.traders.create_trader(trader_id, AlpacaCredentials(key, "S-" + key))


def write(world: World, trader_id: str, name: str, text: str) -> None:
    (world.core.traders.folder_of(trader_id) / name).write_text(text, encoding="utf-8")


def position(symbol: str) -> Position:
    return Position(
        symbol=symbol,
        qty=Decimal("5"),
        side="long",
        avg_entry_price=Decimal("100"),
        market_value=Decimal("500"),
        unrealized_pl=Decimal("0"),
    )


def test_the_wake_input_holds_all_six_parts_in_order(world: World) -> None:
    make_trader(world)
    write(world, "swing", "persona.md", "I am a patient swing trader.")
    write(world, "swing", "notes.md", "Watching NVDA for a pullback.")
    write(world, "swing", "wiki/index.md", "- [[nvda]]: NVDA earnings habits")
    world.broker.script(
        "K",
        account=Account(
            equity=Decimal("101234.5"), cash=Decimal("25000"), buying_power=Decimal("50000")
        ),
        positions=[
            Position(
                symbol="AAPL",
                qty=Decimal("10"),
                side="long",
                avg_entry_price=Decimal("190"),
                market_value=Decimal("2000"),
                unrealized_pl=Decimal("100"),
            )
        ],
    )
    alarm = world.core.alarms.set_time_alarm(
        "swing", datetime(2026, 1, 6, 15, 30, tzinfo=timezone.utc), note="Check the open"
    )
    world.core.nudges.nudge("swing", "How is the market looking?")

    world.core.runner.run_until_idle()

    message = world.harness.requests[0].input_message
    parts = [
        "I am a patient swing trader.",
        "$101,234.50",
        "AAPL",
        "Watching NVDA for a pullback.",
        "[[nvda]]: NVDA earnings habits",
        alarm.id,
        "How is the market looking?",
    ]
    positions = [message.index(part) for part in parts]
    assert positions == sorted(positions)
    assert "2026-01-06 15:30 UTC" in message
    assert "Check the open" in message


def test_each_trader_wakes_with_its_own_account(world: World) -> None:
    make_trader(world, "swing", key="SWING")
    make_trader(world, "intraday", key="INTRA")
    world.broker.script("SWING", positions=[position("AAPL")])
    world.broker.script("INTRA", positions=[position("TSLA")])
    world.core.nudges.nudge("swing", "Hello")
    world.core.nudges.nudge("intraday", "Hello")

    world.core.runner.run_until_idle()

    by_trader = {r.trader_id: r.input_message for r in world.harness.requests}
    assert "AAPL" in by_trader["swing"] and "TSLA" not in by_trader["swing"]
    assert "TSLA" in by_trader["intraday"] and "AAPL" not in by_trader["intraday"]


def test_a_trader_with_no_positions_is_told_so(world: World) -> None:
    make_trader(world)
    world.core.nudges.nudge("swing", "Hello")

    world.core.runner.run_until_idle()

    assert "No open positions." in world.harness.requests[0].input_message


def test_a_trader_still_wakes_when_the_broker_cannot_be_reached(world: World) -> None:
    make_trader(world)
    world.broker.error = ConnectionError("broker down")
    world.core.nudges.nudge("swing", "Hello")

    world.core.runner.run_until_idle()

    [request] = world.harness.requests
    assert "Unavailable: the broker could not be reached" in request.input_message
    assert "Hello" in request.input_message
    [session] = world.core.sessions.list_for_trader("swing")
    assert session.outcome == "succeeded"



def test_each_session_gets_the_alpaca_mcp_with_its_own_traders_keys_only(world: World) -> None:
    make_trader(world, "swing", key="SWING")
    make_trader(world, "intraday", key="INTRA")
    world.core.nudges.nudge("swing", "Hello")
    world.core.nudges.nudge("intraday", "Hello")

    world.core.runner.run_until_idle()

    by_trader = {r.trader_id: r.mcp_servers["alpaca"] for r in world.harness.requests}
    assert by_trader["swing"] == {
        "type": "stdio",
        "command": "uvx",
        "args": ["alpaca-mcp-server==2.4.1"],
        "env": {
            "ALPACA_API_KEY": "SWING",
            "ALPACA_SECRET_KEY": "S-SWING",
            "ALPACA_PAPER_TRADE": "true",
        },
    }
    assert by_trader["intraday"]["env"]["ALPACA_API_KEY"] == "INTRA"
    assert "SWING" not in repr(world.harness.requests)
