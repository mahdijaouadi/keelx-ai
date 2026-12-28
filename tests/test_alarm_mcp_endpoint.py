"""Each Trader's Alarm MCP endpoint, called over HTTP the way a session calls it,
and the Alarm routes of the HTTP API."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from keelx.adapters.inbound.web.app import create_app
from keelx.core import build_core
from keelx.domain.harness import HarnessRequest
from keelx.domain.trader import AlpacaCredentials

from .conftest import World

MCP_HEADERS = {
    "accept": "application/json, text/event-stream",
    "content-type": "application/json",
    "mcp-protocol-version": "2025-06-18",
}


@pytest.fixture
def client(world: World) -> Iterator[TestClient]:
    with TestClient(create_app(lambda: world.core), base_url="http://127.0.0.1:8000") as client:
        # The test drives the Scheduler, the Watcher and the runner itself, on its own thread.
        world.core.runner.stop()
        world.core.scheduler.stop()
        world.core.watcher.stop()
        for trader_id in ("swing", "intraday"):
            world.core.traders.create_trader(trader_id, AlpacaCredentials("K", "S"))
        yield client


def call_tool(
    client: TestClient, url: str, tool: str, arguments: dict[str, Any] | None = None
) -> dict[str, Any]:
    response = client.post(
        url,
        headers=MCP_HEADERS,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": tool, "arguments": arguments or {}},
        },
    )
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()["result"]
    return result


def structured(result: dict[str, Any]) -> Any:
    assert not result["isError"], result
    content = result["structuredContent"]
    return content.get("result", content)


def test_a_trader_sets_lists_and_cancels_alarms_through_its_endpoint_during_a_session(
    world: World, client: TestClient
) -> None:
    calls: dict[str, Any] = {}

    def use_alarm_tools(request: HarnessRequest) -> None:
        url = request.mcp_servers["keelx"]["url"]
        keep = structured(
            call_tool(
                client,
                url,
                "set_time_alarm",
                {
                    "fire_at": "2026-01-05T10:00:00-05:00",
                    "note": "Check the open",
                },
            )
        )
        drop = structured(
            call_tool(
                client,
                url,
                "set_time_alarm",
                {
                    "fire_at": "2026-01-05T16:00:00Z",
                },
            )
        )
        calls["listed"] = structured(call_tool(client, url, "list_alarms"))
        calls["cancel"] = call_tool(client, url, "cancel_alarm", {"alarm_id": drop["id"]})
        calls["keep"], calls["drop"] = keep, drop

    world.harness.script(during=use_alarm_tools)
    world.core.nudges.nudge("swing", "Set your Alarms")
    world.core.runner.run_until_idle()

    keep, drop = calls["keep"], calls["drop"]
    assert keep["fire_at"] == "2026-01-05T15:00:00+00:00"
    assert keep["note"] == "Check the open"
    assert [a["id"] for a in calls["listed"]] == [keep["id"], drop["id"]]
    assert not calls["cancel"]["isError"]

    world.clock.advance(timedelta(hours=3))
    world.core.scheduler.fire_due()
    world.core.runner.run_until_idle()

    _, woken = world.harness.requests
    assert keep["id"] in woken.input_message and "Check the open" in woken.input_message
    assert drop["id"] not in woken.input_message


def test_one_traders_endpoint_never_exposes_or_changes_another_traders_alarms(
    world: World, client: TestClient
) -> None:
    swing, intraday = "/traders/swing/mcp", "/traders/intraday/mcp"
    alarm = structured(
        call_tool(
            client,
            swing,
            "set_time_alarm",
            {
                "fire_at": "2026-01-05T15:00:00Z",
            },
        )
    )

    assert structured(call_tool(client, intraday, "list_alarms")) == []
    refused = call_tool(client, intraday, "cancel_alarm", {"alarm_id": alarm["id"]})
    assert refused["isError"]
    assert [a["id"] for a in structured(call_tool(client, swing, "list_alarms"))] == [alarm["id"]]


def test_mistakes_come_back_as_tool_errors_the_trader_can_read(
    world: World, client: TestClient
) -> None:
    url = "/traders/swing/mcp"
    past = call_tool(client, url, "set_time_alarm", {"fire_at": "2026-01-05T14:00:00Z"})
    naive = call_tool(client, url, "set_time_alarm", {"fire_at": "2026-01-05T15:00:00"})
    unknown = call_tool(client, "/traders/nobody/mcp", "list_alarms")

    for result, words in [(past, "not in the future"), (naive, "timezone"), (unknown, "not found")]:
        assert result["isError"]
        assert words in result["content"][0]["text"]


def test_the_endpoint_refuses_requests_for_a_non_loopback_host(client: TestClient) -> None:
    response = client.post(
        "/traders/swing/mcp",
        headers={**MCP_HEADERS, "host": "attacker.example"},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
    )
    assert response.status_code == 421


def test_the_api_lists_and_cancels_a_traders_alarms(world: World, client: TestClient) -> None:
    first = structured(
        call_tool(
            client,
            "/traders/swing/mcp",
            "set_time_alarm",
            {
                "fire_at": "2026-01-05T15:00:00Z",
                "note": "First",
            },
        )
    )
    second = structured(
        call_tool(
            client,
            "/traders/swing/mcp",
            "set_time_alarm",
            {
                "fire_at": "2026-01-05T16:00:00Z",
            },
        )
    )

    listed = client.get("/traders/swing/alarms").json()
    assert [(a["id"], a["status"], a["note"]) for a in listed] == [
        (first["id"], "active", "First"),
        (second["id"], "active", None),
    ]
    assert client.get("/traders/intraday/alarms").json() == []

    assert client.delete(f"/traders/intraday/alarms/{first['id']}").status_code == 404
    assert client.delete(f"/traders/swing/alarms/{first['id']}").status_code == 204
    assert client.delete(f"/traders/swing/alarms/{first['id']}").status_code == 404
    assert client.get("/traders/nobody/alarms").status_code == 404
    assert [a["id"] for a in client.get("/traders/swing/alarms").json()] == [second["id"]]


def test_a_session_reaches_its_endpoint_when_keelx_binds_a_specific_address(world: World) -> None:
    settings = replace(world.settings, bind_address="192.168.1.5", port=9000)
    core = build_core(
        settings,
        clock=world.clock,
        harness=world.harness,
        broker=world.broker,
        market_data=world.market_data,
    )
    core.traders.create_trader("swing", AlpacaCredentials("K", "S"))
    core.nudges.nudge("swing", "Hello")
    core.runner.run_until_idle()
    url = world.harness.requests[0].mcp_servers["keelx"]["url"]
    assert url == "http://192.168.1.5:9000/traders/swing/mcp"

    with TestClient(create_app(lambda: core), base_url="http://192.168.1.5:9000") as client:
        assert structured(call_tool(client, url, "list_alarms")) == []


def test_a_trader_sets_a_price_alarm_through_its_endpoint_and_is_woken_by_the_cross(
    world: World, client: TestClient
) -> None:
    url = "/traders/swing/mcp"
    alarm = structured(
        call_tool(
            client,
            url,
            "set_price_alarm",
            {
                "symbol": "nvda",
                "level": 135.5,
                "direction": "down",
                "note": "Buy the dip",
            },
        )
    )
    assert (alarm["kind"], alarm["symbol"], alarm["level"], alarm["direction"]) == (
        "price",
        "NVDA",
        "135.5",
        "down",
    )
    assert [a["id"] for a in structured(call_tool(client, url, "list_alarms"))] == [alarm["id"]]
    assert client.get("/traders/intraday/alarms").json() == []
    [listed] = client.get("/traders/swing/alarms").json()
    assert (listed["symbol"], listed["level"], listed["direction"]) == ("NVDA", "135.5", "down")

    world.market_data.script_bar("NVDA", world.clock.now(), high="137", low="135.20")
    world.clock.advance(timedelta(minutes=10))
    world.core.watcher.tick_due()
    world.core.runner.run_until_idle()

    [woken] = world.harness.requests
    assert woken.trader_id == "swing"
    assert alarm["id"] in woken.input_message and "Buy the dip" in woken.input_message


def test_an_invalid_price_alarm_comes_back_as_a_tool_error(client: TestClient) -> None:
    url = "/traders/swing/mcp"
    for arguments, words in [
        ({"symbol": "AAPL", "level": -1, "direction": "up"}, "positive"),
        ({"symbol": "not a ticker", "level": 10, "direction": "up"}, "symbol"),
    ]:
        result = call_tool(client, url, "set_price_alarm", arguments)
        assert result["isError"]
        assert words in result["content"][0]["text"]
