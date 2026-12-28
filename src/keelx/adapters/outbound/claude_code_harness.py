"""Harness adapter for Claude Code: a headless `claude -p` child process.

The session runs with the Trader's folder as its working directory, receives
the input message on stdin, and streams structured JSON events on stdout.
Those events are the raw output; they are also converted into the keelx
transcript format.

With a telemetry endpoint, Claude Code's own OpenTelemetry export (events
and beta traces, no metrics) goes there too, tagged with the session's `trader_id`
and `session_id`, and its spans join the trace of the keelx session span.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from opentelemetry import propagate

from keelx.domain.harness import HarnessRequest, HarnessResult
from keelx.domain.transcript import Event, Message, ToolCall, ToolResult, Transcript, Usage


class ClaudeCodeHarness:
    def __init__(
        self, executable: str = "claude", *, telemetry_endpoint: str | None = None
    ) -> None:
        self._executable = executable
        self._telemetry_endpoint = telemetry_endpoint

    def run(self, request: HarnessRequest) -> HarnessResult:
        executable = shutil.which(self._executable)  # finds claude.cmd on Windows too
        if executable is None:
            return HarnessResult(
                outcome="failed",
                transcript=Transcript(input=request.input_message),
                error=f"The {self._executable!r} command was not found on PATH",
            )
        # The MCP config holds the Trader's keys: pass it in a file only this
        # user can read, not on the command line, where any process can see it.
        mcp_config = _write_private_json({"mcpServers": request.mcp_servers})
        try:
            command = [
                executable,
                "--print",
                "--output-format",
                "stream-json",
                "--verbose",
                "--no-session-persistence",
                # Only this session's MCP servers, and none of the operator's own settings.
                "--strict-mcp-config",
                "--mcp-config",
                str(mcp_config),
                "--setting-sources",
                "project,local",
                # Headless, a tool call needing permission is refused: allow every
                # tool of the MCP servers this session was given. Kept before
                # another option, which ends the flag's list of values.
                *(
                    ["--allowedTools", ",".join(f"mcp__{name}" for name in request.mcp_servers)]
                    if request.mcp_servers
                    else []
                ),
                # Folders outside the Trader's own it may read, such as the
                # transcripts a Dream checks. Also ends its list with an option.
                *(
                    ["--add-dir", *(str(d) for d in request.readable_dirs)]
                    if request.readable_dirs
                    else []
                ),
                "--permission-mode",
                permission_mode(request),
            ]
            process = subprocess.Popen(
                command,
                cwd=request.working_dir,
                env={
                    **os.environ,
                    **telemetry_env(request, self._telemetry_endpoint),
                    **request.env,
                },
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                # Its own process group, so a timeout stops claude and everything it started.
                **_new_process_group(),
            )
            timed_out = False
            try:
                stdout, stderr = process.communicate(
                    request.input_message, timeout=request.timeout.total_seconds()
                )
            except subprocess.TimeoutExpired:
                timed_out = True
                _kill_process_group(process)
                try:
                    stdout, stderr = process.communicate(timeout=_GRACE_SECONDS)
                except subprocess.TimeoutExpired:
                    # A grandchild still holds the pipes open: give up on the rest of the output.
                    stdout, stderr = "", ""
        finally:
            mcp_config.unlink(missing_ok=True)

        transcript, result_event = parse_stream_json(request.input_message, stdout)
        if timed_out:
            return HarnessResult(
                outcome="timed_out",
                transcript=transcript,
                raw_output=stdout,
                error=f"Stopped after the session timeout of {request.timeout}",
            )
        is_error = result_event is None or bool(result_event.get("is_error"))
        if process.returncode != 0 or is_error:
            detail = (result_event or {}).get("subtype") or stderr.strip()[-2000:]
            return HarnessResult(
                outcome="failed",
                transcript=transcript,
                raw_output=stdout,
                error=f"claude exited with code {process.returncode}: {detail or 'no detail'}",
            )
        return HarnessResult(outcome="succeeded", transcript=transcript, raw_output=stdout)


_GRACE_SECONDS = 10
SKILL_TOOL = "Skill"


def permission_mode(request: HarnessRequest) -> str:
    """With full access, no tool call needs approval. Otherwise file edits are
    still accepted: the Trader keeps its memory by editing files in its own folder."""
    return "bypassPermissions" if request.full_access else "acceptEdits"


def telemetry_env(request: HarnessRequest, endpoint: str | None) -> dict[str, str]:
    """The environment that has Claude Code send its own events and traces,
    and no metrics, to `endpoint` over OTLP/HTTP, tagged with the session's
    IDs, as a child of the span current on this thread. Empty without an
    endpoint."""
    if endpoint is None:
        return {}
    env = {
        "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
        "CLAUDE_CODE_ENHANCED_TELEMETRY_BETA": "1",  # its traces are beta
        "OTEL_METRICS_EXPORTER": "none",  # session totals are on the keelx.session span
        "OTEL_LOGS_EXPORTER": "otlp",
        "OTEL_TRACES_EXPORTER": "otlp",
        "OTEL_EXPORTER_OTLP_PROTOCOL": "http/protobuf",
        "OTEL_EXPORTER_OTLP_ENDPOINT": endpoint,
        # Trader and session IDs are plain ASCII with no ",", "=" or spaces.
        "OTEL_RESOURCE_ATTRIBUTES": (
            f"trader_id={request.trader_id},session_id={request.session_id}"
        ),
    }
    carrier: dict[str, str] = {}
    propagate.inject(carrier)  # traceparent and tracestate of the current span
    for header, value in carrier.items():
        env[header.upper()] = value
    return env


def _write_private_json(data: dict[str, Any]) -> Path:
    """Write `data` to a new temp file readable by this user only (mkstemp's mode is 0600)."""
    fd, name = tempfile.mkstemp(prefix="keelx-mcp-", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as file:
        json.dump(data, file)
    return Path(name)


def _new_process_group() -> dict[str, Any]:
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def _kill_process_group(process: subprocess.Popen[str]) -> None:
    if sys.platform == "win32":
        # claude is often claude.cmd: kill the whole tree, not just cmd.exe.
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(process.pid)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    process.kill()


def parse_stream_json(input_message: str, stdout: str) -> tuple[Transcript, dict[str, Any] | None]:
    """Convert Claude Code's stream-json output into a keelx transcript.

    Returns the transcript and the final `result` event, if the stream got that far.
    """
    events: list[Event] = []
    result: dict[str, Any] | None = None
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue
        kind = event.get("type")
        if kind in ("assistant", "user"):
            content = event.get("message", {}).get("content", [])
            if isinstance(content, str):
                events.append(Message(kind, content))
                continue
            for block in content:
                events.extend(_convert_block(kind, block))
        elif kind == "result":
            result = event

    usage = (result or {}).get("usage", {})
    return (
        Transcript(
            input=input_message,
            events=tuple(events),
            final_reply=(result or {}).get("result"),
            usage=Usage(
                input_tokens=usage.get("input_tokens", 0),
                output_tokens=usage.get("output_tokens", 0),
                cache_write_tokens=usage.get("cache_creation_input_tokens", 0),
                cache_read_tokens=usage.get("cache_read_input_tokens", 0),
            ),
        ),
        result,
    )


def _convert_block(role: str, block: dict[str, Any]) -> list[Event]:
    kind = block.get("type")
    if kind == "text":
        return [Message("assistant" if role == "assistant" else "user", block.get("text", ""))]
    if kind == "tool_use":
        name = block.get("name", "")
        arguments = block.get("input", {})
        return [ToolCall(block.get("id", ""), name, arguments, skill=_skill_of(name, arguments))]
    if kind == "tool_result":
        content = block.get("content", "")
        if isinstance(content, list):
            content = "\n".join(part.get("text", "") for part in content if isinstance(part, dict))
        return [ToolResult(block.get("tool_use_id", ""), str(content), bool(block.get("is_error")))]
    return []


def _skill_of(tool: str, arguments: Any) -> str | None:
    """The skill a tool call loaded: Claude Code loads one with its Skill tool."""
    if tool != SKILL_TOOL or not isinstance(arguments, dict):
        return None
    skill = arguments.get("skill") or arguments.get("command")  # older versions said command
    return skill if isinstance(skill, str) and skill else None
