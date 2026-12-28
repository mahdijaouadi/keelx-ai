"""Credentials are write-only: no API response ever includes them.

HTTP routing is otherwise untested; these tests cover the views and error
handling that keep credentials out of responses.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from keelx.adapters.inbound.web.app import create_app

from .conftest import World

KEY, SECRET = "PKLEAKCHECK", "leak-check-secret"


@pytest.fixture
def client(world: World) -> Iterator[TestClient]:
    with TestClient(create_app(lambda: world.core), base_url="http://127.0.0.1:8000") as client:
        yield client


def test_no_trader_response_includes_credentials(client: TestClient) -> None:
    body = {"id": "swing", "alpaca_api_key": KEY, "alpaca_secret_key": SECRET}
    responses = [
        client.post("/traders", json=body),
        client.post("/traders", json=body),  # duplicate
        client.post("/traders", json={**body, "id": "Not Valid"}),
        client.post("/traders", json={"id": "x", "alpaca_api_key": KEY}),  # missing secret
        client.post("/traders", json={**body, "id": 7}),
        client.get("/traders"),
        client.get("/traders/swing"),
    ]

    assert [r.status_code for r in responses] == [201, 409, 422, 422, 422, 200, 200]
    for response in responses:
        assert KEY not in response.text and SECRET not in response.text, response.text
    assert responses[-1].json()["id"] == "swing"
