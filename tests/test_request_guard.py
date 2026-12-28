"""Requests forged by a web page open in the operator's browser are refused:
a foreign Origin (cross-site requests) or a foreign Host (DNS rebinding)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from keelx.adapters.inbound.web.app import create_app
from keelx.domain.trader import AlpacaCredentials

from .conftest import World


@contextmanager
def serving(world: World, *, bind_address: str = "127.0.0.1") -> Iterator[TestClient]:
    world.settings = replace(world.settings, bind_address=bind_address)
    core = world.restart()
    core.traders.create_trader("swing", AlpacaCredentials("K", "S"))
    with TestClient(create_app(lambda: core), base_url="http://127.0.0.1:8000") as client:
        # Nothing may start on its own: what is accepted stays pending.
        core.runner.stop()
        yield client


@pytest.fixture
def client(world: World) -> Iterator[TestClient]:
    with serving(world) as client:
        yield client


@pytest.mark.parametrize(
    "origin",
    [
        "http://attacker.example",
        "http://localhost:3000",  # another program on this machine
        "http://127.0.0.1:8000.attacker.example",
        "null",  # a sandboxed page or a local file
    ],
)
def test_a_foreign_origin_is_refused_and_changes_nothing(
    world: World, client: TestClient, origin: str
) -> None:
    headers = {"origin": origin}

    assert client.post("/traders/swing/pause", headers=headers).status_code == 403
    assert client.post("/traders/swing/dreams", headers=headers).status_code == 403

    assert not world.core.traders.get_trader("swing").paused
    assert world.core.store.dreams.queued("swing") is None


@pytest.mark.parametrize(
    "host", ["attacker.example", "attacker.example:8000", "localhost.attacker.example", "10.0.0.7"]
)
def test_a_foreign_host_is_refused_on_every_route(
    world: World, client: TestClient, host: str
) -> None:
    # After DNS rebinding the page's Origin matches its Host.
    headers = {"host": host, "origin": f"http://{host}"}

    nudge = client.post("/traders/swing/nudges", json={"message": "Sell"}, headers=headers)
    assert nudge.status_code == 421
    for path in ("/traders", "/openapi.json", "/docs"):
        assert client.get(path, headers=headers).status_code == 421

    assert world.core.store.sessions.traders_with_pending() == []


@pytest.mark.parametrize("host", ["", "localhost:", "localhost:80a", "[::1", "::1", "a@localhost"])
def test_a_malformed_host_is_refused(client: TestClient, host: str) -> None:
    assert client.get("/traders", headers={"host": host}).status_code == 421


def test_repeated_headers_are_refused(client: TestClient) -> None:
    hosts = [("host", "localhost:8000"), ("host", "attacker.example")]
    assert client.get("/traders", headers=hosts).status_code == 421
    origins = [("origin", "http://127.0.0.1:8000"), ("origin", "http://attacker.example")]
    assert client.get("/traders", headers=origins).status_code == 403


@pytest.mark.parametrize("host", ["127.0.0.1:8000", "localhost:8000", "LOCALHOST", "[::1]:8000"])
def test_curl_and_keelx_own_pages_are_accepted(client: TestClient, host: str) -> None:
    assert client.post("/traders/swing/pause", headers={"host": host}).status_code == 200
    own_page = {"host": host, "origin": f"http://{host}"}
    assert client.post("/traders/swing/resume", headers=own_page).status_code == 200


@pytest.mark.parametrize(
    ("bind_address", "host", "status"),
    [
        ("192.168.1.5", "192.168.1.5:8000", 200),
        ("192.168.1.5", "192.168.1.6:8000", 421),
        ("fd00::5", "[fd00::5]:8000", 200),
        ("0.0.0.0", "192.168.1.6:8000", 200),
        ("0.0.0.0", "[fd00::5]:8000", 200),
        ("0.0.0.0", "attacker.example:8000", 421),
        ("::", "192.168.1.6:8000", 200),
    ],
)
def test_the_bind_address_decides_which_other_hosts_are_accepted(
    world: World, bind_address: str, host: str, status: int
) -> None:
    with serving(world, bind_address=bind_address) as client:
        assert client.get("/traders", headers={"host": host}).status_code == status
