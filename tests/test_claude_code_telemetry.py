"""The Claude Code adapter configures Claude Code's own OpenTelemetry export
with the session's Trader and session IDs, inside the session's trace. A pure
function: no `claude` process is started."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider

from keelx.adapters.outbound.claude_code_harness import telemetry_env
from keelx.domain.harness import HarnessRequest

REQUEST = HarnessRequest(
    session_id="0123abcd",
    trader_id="swing",
    working_dir=Path("traders/swing"),
    input_message="Wake input",
    timeout=timedelta(minutes=30),
)


def test_claude_code_exports_its_telemetry_tagged_with_the_session_ids() -> None:
    env = telemetry_env(REQUEST, "http://127.0.0.1:4318")

    assert env["CLAUDE_CODE_ENABLE_TELEMETRY"] == "1"
    assert env["OTEL_EXPORTER_OTLP_ENDPOINT"] == "http://127.0.0.1:4318"
    assert env["OTEL_EXPORTER_OTLP_PROTOCOL"] == "http/protobuf"
    for signal in ("LOGS", "TRACES"):
        assert env[f"OTEL_{signal}_EXPORTER"] == "otlp"
    assert env["OTEL_RESOURCE_ATTRIBUTES"] == "trader_id=swing,session_id=0123abcd"
    assert "TRACEPARENT" not in env


def test_claude_code_sends_no_metrics() -> None:
    env = telemetry_env(REQUEST, "http://127.0.0.1:4318")

    assert env["OTEL_METRICS_EXPORTER"] == "none"


def test_claude_code_joins_the_trace_of_the_current_session_span() -> None:
    span = TracerProvider().get_tracer("test").start_span("keelx.session")
    context = span.get_span_context()

    with trace.use_span(span, end_on_exit=True):
        env = telemetry_env(REQUEST, "http://127.0.0.1:4318")

    assert env["TRACEPARENT"] == (
        f"00-{context.trace_id:032x}-{context.span_id:016x}-{int(context.trace_flags):02x}"
    )


def test_no_endpoint_leaves_claude_codes_telemetry_alone() -> None:
    assert telemetry_env(REQUEST, None) == {}
