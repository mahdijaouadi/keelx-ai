from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest

from keelx.config.settings import Settings
from keelx.core import Core, build_core

from .fakes import FakeBroker, FakeClock, FakeHarness, FakeMarketData


@dataclass
class World:
    """The application core wired to fakes and a real SQLite file."""

    settings: Settings
    clock: FakeClock
    broker: FakeBroker
    market_data: FakeMarketData
    harness: FakeHarness
    core: Core

    def restart(self) -> Core:
        """Simulate a server restart: a fresh core on the same data folder."""
        self.core = build_core(
            self.settings,
            clock=self.clock,
            harness=self.harness,
            broker=self.broker,
            market_data=self.market_data,
        )
        return self.core


@pytest.fixture
def world(tmp_path: Path) -> World:
    settings = Settings(data_dir=tmp_path / "keelx-data")
    clock = FakeClock()
    harness = FakeHarness()
    broker = FakeBroker()
    market_data = FakeMarketData()
    return World(
        settings=settings,
        clock=clock,
        broker=broker,
        market_data=market_data,
        harness=harness,
        core=build_core(
            settings, clock=clock, harness=harness, broker=broker, market_data=market_data
        ),
    )
