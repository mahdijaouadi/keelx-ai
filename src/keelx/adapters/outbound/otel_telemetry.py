"""OpenTelemetry adapter for the Telemetry port.

Traces: a Wake is a `keelx.wake` span, from when its oldest Nudge or Firing
arrived to the end of its session, around a `keelx.session` span for the run
itself. A Dream is a `keelx.session` span alone. Span times are the session's
own recorded times, so a session's duration is its span's.

A finished session's totals (tokens, turns, tool calls, skills, and trades when
known) are attributes of its `keelx.session` span. keelx sends no metrics.

Every span carries `trader_id` and `session_id`; session spans also carry
`kind` and `outcome`.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import SERVICE_NAME, Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Status, StatusCode
from opentelemetry.util.types import AttributeValue

from keelx.domain.wake import Session, WakeBatch

logger = logging.getLogger("keelx.telemetry")

SERVICE = "keelx"


class OtelTelemetry:
    def __init__(self, tracer_provider: TracerProvider) -> None:
        self._tracer_provider = tracer_provider
        self._tracer = tracer_provider.get_tracer(SERVICE)

    @classmethod
    def to_endpoint(cls, endpoint: str) -> OtelTelemetry:
        """Send traces over OTLP/HTTP to `endpoint`, such as
        http://127.0.0.1:4318 for the local otel-lgtm stack."""
        base = endpoint.rstrip("/")
        resource = Resource.create({SERVICE_NAME: SERVICE})
        tracer_provider = TracerProvider(resource=resource)
        tracer_provider.add_span_processor(
            BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{base}/v1/traces"))
        )
        return cls(tracer_provider)

    @contextmanager
    def session(
        self, session: Session, batch: WakeBatch | None
    ) -> Iterator[Callable[[Session], None]]:
        ids: dict[str, AttributeValue] = {
            "trader_id": session.trader_id,
            "session_id": session.id,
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
        span.set_attribute("outcome", outcome)
        if session.outcome != "succeeded":
            span.set_status(Status(StatusCode.ERROR, session.error or session.outcome))
        totals = session.totals
        if totals is None:
            return
        span.set_attributes(
            {
                "input_tokens": totals.input_tokens,
                "output_tokens": totals.output_tokens,
                "cache_write_tokens": totals.cache_write_tokens,
                "cache_read_tokens": totals.cache_read_tokens,
                "turns": totals.turns,
                "tool_calls": totals.tool_calls,
                "skills": list(totals.skills),
            }
        )
        if totals.trades is not None:  # Unknown when the Broker could not tell.
            span.set_attribute("trades", totals.trades)

    def shutdown(self) -> None:
        self._tracer_provider.shutdown()


_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def _ns(moment: datetime) -> int:
    """Nanoseconds since the epoch, exactly: a float timestamp would round."""
    return (moment - _EPOCH) // timedelta(microseconds=1) * 1_000
