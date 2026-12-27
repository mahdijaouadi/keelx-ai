"""KEELX_FULL_ACCESS lets Wakes use any tool without approval, and never Dreams."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest

from keelx.adapters.outbound.claude_code_harness import permission_mode
from keelx.domain.harness import HarnessRequest
from keelx.domain.trader import AlpacaCredentials

from .conftest import World


@pytest.mark.parametrize("full_access", [True, False])
def test_a_wake_gets_the_servers_full_access_setting(world: World, full_access: bool) -> None:
    world.settings = replace(world.settings, full_access=full_access)
    core = world.restart()
    core.traders.create_trader("swing", AlpacaCredentials("K", "S"))

    core.nudges.nudge("swing", "Run your screen.")
    core.runner.run_until_idle()

    [request] = world.harness.requests
    assert request.full_access is full_access


def test_a_dream_never_gets_full_access(world: World) -> None:
    world.settings = replace(world.settings, full_access=True)
    core = world.restart()
    core.traders.create_trader("swing", AlpacaCredentials("K", "S"))

    core.dreams.request("swing")
    core.runner.run_until_idle()

    [request] = world.harness.requests
    assert request.full_access is False


@pytest.mark.parametrize(
    ("full_access", "mode"), [(True, "bypassPermissions"), (False, "acceptEdits")]
)
def test_claude_code_skips_approvals_only_with_full_access(full_access: bool, mode: str) -> None:
    request = HarnessRequest(
        session_id="0123abcd",
        trader_id="swing",
        working_dir=Path("traders/swing"),
        input_message="Wake input",
        timeout=timedelta(minutes=30),
        full_access=full_access,
    )

    assert permission_mode(request) == mode
