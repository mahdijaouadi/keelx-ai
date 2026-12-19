"""Harness adapter for Claude Code: a headless `claude -p` child process.

The session runs with the Trader's folder as its working directory, receives
the input message on stdin, and streams structured JSON events on stdout.
Those events are the raw output; they are also converted into the keelx
transcript format.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from typing import Any

from keelx.domain.harness import HarnessRequest, HarnessResult
from keelx.domain.transcript import Event, Message, ToolCall, ToolResult, Transcript, Usage


class ClaudeCodeHarness:
    def __init__(self, executable: str = "claude") -> None:
        self._executable = executable

    def run(self, request: HarnessRequest) -> HarnessResult:
        executable = shutil.which(self._executable)  # finds claude.cmd on Windows too
        if executable is None:
            return HarnessResult(
                outcome="failed",
                transcript=Transcript(input=request.input_message),
                error=f"The {self._executable!r} command was not found on PATH",
            )
        command = [
            executable,
            "--print",
            "--output-format", "stream-json",
            "--verbose",
            "--no-session-persistence",
            # Only this session's MCP servers, and none of the operator's own settings.
            "--strict-mcp-config",
            "--mcp-config", json.dumps(request.mcp_config),
            "--setting-sources", "project,local",
            # The Trader keeps its memory by editing files in its own folder.
            "--permission-mode", "acceptEdits",
        ]
        process = subprocess.Popen(
            command,
            cwd=request.working_dir,
            env={**os.environ, **request.env},
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        timed_out = False
        try:
            stdout, stderr = process.communicate(
                request.input_message, timeout=request.timeout.total_seconds()
            )
        except subprocess.TimeoutExpired:
            timed_out = True
            process.kill()
            stdout, stderr = process.communicate()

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
        return [ToolCall(block.get("id", ""), block.get("name", ""), block.get("input", {}))]
    if kind == "tool_result":
        content = block.get("content", "")
        if isinstance(content, list):
            content = "\n".join(
                part.get("text", "") for part in content if isinstance(part, dict)
            )
        return [ToolResult(block.get("tool_use_id", ""), str(content), bool(block.get("is_error")))]
    return []
