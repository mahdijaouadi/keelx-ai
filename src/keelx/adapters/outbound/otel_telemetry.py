"""OpenTelemetry adapter for the Telemetry port.

Traces: a Wake is a `keelx.wake` span, from when its oldest Nudge or Firing
arrived to the end of its session, around a `keelx.session` span for the run
itself. A Dream is a `keelx.session` span alone. Span times are the session's
own recorded times.

Metrics: one histogram per session total (`keelx.session.duration`,
`keelx.session.input_tokens`, ...), each recorded once per session, plus
`keelx.session.skill_uses`, counted once per skill a session used.

Every span and data point carries `trader_id` and `session_id`; session spans
and data points also carry `kind` and `outcome`.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.metrics import Counter, Histogram, MeterProvider
from opentelemetry.sdk.metrics.export import (
    AggregationTemporality,
    PeriodicExportingMetricReader,
)
from opentelemetry.sdk.resources import SERVICE_NAME, Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Status, StatusCode
from opentelemetry.util.types import AttributeValue

from keelx.domain.wake import Session, WakeBatch

logger = logging.getLogger("keelx.telemetry")

SERVICE = "keelx"

_TOKEN_BUCKETS = [0, 1_000, 5_000, 10_000, 25_000, 50_000, 100_000, 250_000, 500_000,
                  1_000_000, 2_500_000, 5_000_000]
_COUNT_BUCKETS = [0, 1, 2, 3, 5, 10, 20, 50, 100, 200, 500]
_DURATION_BUCKETS = [5, 15, 30, 60, 120, 300, 600, 900, 1_800, 3_600, 7_200]


class OtelTelemetry:
    def __init__(self, tracer_provider: TracerProvider, meter_provider: MeterProvider) -> None:
        self._tracer_provider = tracer_provider
        self._meter_provider = meter_provider
        self._tracer = tracer_provider.get_tracer(SERVICE)
        meter = meter_provider.get_meter(SERVICE)

        def histogram(name: str, unit: str, description: str, buckets: list[int]) -> Histogram:
            created = meter.create_histogram(
                f"keelx.session.{name}", unit=unit, description=description,
                explicit_bucket_boundaries_advisory=buckets,
            )
            assert isinstance(created, Histogram)
            return created

        self._duration = histogram("duration", "s", "How long a session ran", _DURATION_BUCKETS)
        self._tokens = {
            kind: histogram(f"{kind}_tokens", "{token}", f"A session's {label} tokens",
                            _TOKEN_BUCKETS)
            for kind, label in (
                ("input", "input"), ("output", "output"),
                ("cache_write", "cache-write"), ("cache_read", "cache-read"),
            )
        }
        self._turns = histogram("turns", "{turn}", "A session's assistant turns", _COUNT_BUCKETS)
        self._tool_calls = histogram(
            "tool_calls", "{call}", "A session's tool calls", _COUNT_BUCKETS
        )
        self._skills = histogram(
            "skills", "{skill}", "How many skills a session used", _COUNT_BUCKETS
        )
        self._trades = histogram(
            "trades", "{order}", "Orders created while a session ran", _COUNT_BUCKETS
        )
        skill_uses = meter.create_counter(
            "keelx.session.skill_uses", unit="{session}",
            description="Sessions that used a skill, by skill",
        )
        assert isinstance(skill_uses, Counter)
        self._skill_uses = skill_uses

    @classmethod
    def to_endpoint(cls, endpoint: str, *, export_interval: float = 15.0) -> OtelTelemetry:
        """Send traces and metrics over OTLP/HTTP to `endpoint`, such as
        http://127.0.0.1:4318 for the local otel-lgtm stack."""
        base = endpoint.rstrip("/")
        resource = Resource.create({SERVICE_NAME: SERVICE})
        tracer_provider = TracerProvider(resource=resource)
        tracer_provider.add_span_processor(
            BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{base}/v1/traces"))
        )
        reader = PeriodicExportingMetricReader(
            OTLPMetricExporter(
                endpoint=f"{base}/v1/metrics",
                preferred_temporality=_DELTA,
            ),
            export_interval_millis=export_interval * 1000,
        )
        meter_provider = MeterProvider(resource=resource, metric_readers=[reader])
        return cls(tracer_provider, meter_provider)

    @contextmanager
    def session(
        self, session: Session, batch: WakeBatch | None
    ) -> Iterator[Callable[[Session], None]]:
        ids: dict[str, AttributeValue] = {
            "trader_id": session.trader_id, "session_id": session.id,
        }
        wake = None
        parent = Context()  # Each Wake or Dream is its own trace.
        if batch is not None:
            arrivals = [n.created_at for n in batch.nudges] + [f.fired_at for f in batch.firings]
            wake = self._tracer.start_span(
                "keelx.wake",
                context=parent,
                attributes={**ids, "nudges": len(batch.nudges), "firings": len(batch.firings)},
                start_time=_ns(min(arrivals, default=session.started_at)),
            )
            parent = trace.set_span_in_context(wake)
        span = self._tracer.start_span(
            "keelx.session",
            context=parent,
            attributes={**ids, "kind": session.kind},
            start_time=_ns(session.started_at),
        )
        ended: list[datetime] = []

        def observe(finished: Session) -> None:
            try:
                self._record(span, finished)
            except Exception:  # Telemetry must never cost a session its outcome.
                logger.exception("Could not record the telemetry of session %s", finished.id)
            if finished.ended_at is not None:
                ended.append(finished.ended_at)

        try:
            with trace.use_span(span, end_on_exit=False):
                yield observe
        finally:
            end_time = _ns(ended[0]) if ended else None
            span.end(end_time=end_time)
            if wake is not None:
                wake.end(end_time=end_time)

    def _record(self, span: trace.Span, session: Session) -> None:
        outcome = session.outcome or "unknown"
        tags: dict[str, AttributeValue] = {
            "trader_id": session.trader_id,
            "session_id": session.id,
            "kind": session.kind,
            "outcome": outcome,
        }
        span.set_attribute("outcome", outcome)
        if session.outcome != "succeeded":
            span.set_status(Status(StatusCode.ERROR, session.error or session.outcome))
        totals, duration = session.totals, session.duration
        if duration is not None:
            self._duration.record(duration.total_seconds(), tags)
        if totals is None:
            return
        tokens = {
            "input": totals.input_tokens,
            "output": totals.output_tokens,
            "cache_write": totals.cache_write_tokens,
            "cache_read": totals.cache_read_tokens,
        }
        for kind, count in tokens.items():
            span.set_attribute(f"{kind}_tokens", count)
            self._tokens[kind].record(count, tags)
        span.set_attribute("turns", totals.turns)
        span.set_attribute("tool_calls", totals.tool_calls)
        span.set_attribute("skills", list(totals.skills))
        self._turns.record(totals.turns, tags)
        self._tool_calls.record(totals.tool_calls, tags)
        self._skills.record(len(totals.skills), tags)
        for skill in totals.skills:
            self._skill_uses.add(1, {**tags, "skill": skill})
        if totals.trades is not None:  # Unknown when the Broker could not tell.
            span.set_attribute("trades", totals.trades)
            self._trades.record(totals.trades, tags)

    def shutdown(self) -> None:
        self._tracer_provider.shutdown()
        self._meter_provider.shutdown()


# Each session's data points are exported once, in the interval it finished,
# and then forgotten: cumulative export would resend every session's series
# for as long as keelx runs.
_DELTA: dict[type, AggregationTemporality] = {
    Histogram: AggregationTemporality.DELTA,
    Counter: AggregationTemporality.DELTA,
}


_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _ns(moment: datetime) -> int:
    """Nanoseconds since the epoch, exactly: a float timestamp would round."""
    return (moment - _EPOCH) // timedelta(microseconds=1) * 1_000
