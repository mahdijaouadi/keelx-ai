from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from keelx.adapters.outbound.otel_telemetry import OtelTelemetry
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
    # What the core's OpenTelemetry adapter exported.
    spans: InMemorySpanExporter
    metrics: InMemoryMetricReader
    telemetry: OtelTelemetry
    core: Core

    def restart(self) -> Core:
        """Simulate a server restart: a fresh core on the same data folder."""
        self.core = build_core(
            self.settings,
            clock=self.clock,
            harness=self.harness,
            broker=self.broker,
            market_data=self.market_data,
            telemetry=self.telemetry,
        )
        return self.core


@pytest.fixture
def world(tmp_path: Path) -> World:
    settings = Settings(data_dir=tmp_path / "keelx-data")
    clock = FakeClock()
    harness = FakeHarness()
    broker = FakeBroker()
    market_data = FakeMarketData()
    spans = InMemorySpanExporter()
    tracer_provider = TracerProvider()
    tracer_provider.add_span_processor(SimpleSpanProcessor(spans))
    metrics = InMemoryMetricReader()
    telemetry = OtelTelemetry(tracer_provider, MeterProvider(metric_readers=[metrics]))
    return World(
        settings=settings,
        clock=clock,
        broker=broker,
        market_data=market_data,
        harness=harness,
        spans=spans,
        metrics=metrics,
        telemetry=telemetry,
        core=build_core(
            settings, clock=clock, harness=harness, broker=broker, market_data=market_data,
            telemetry=telemetry,
        ),
    )
