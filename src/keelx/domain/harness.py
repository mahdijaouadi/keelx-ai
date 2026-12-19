"""What a session asks of the Harness port, and what it gets back."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any

from .transcript import Transcript
from .wake import SessionOutcome


@dataclass(frozen=True)
class HarnessRequest:
    session_id: str
    trader_id: str
    working_dir: Path
    input_message: str
    timeout: timedelta
    mcp_config: dict[str, Any] = field(default_factory=lambda: {"mcpServers": {}})
    env: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class HarnessResult:
    """How the session ended. `raw_output` is the harness's own output, kept for
    debugging; `transcript` is the same session in the keelx format."""

    outcome: SessionOutcome
    transcript: Transcript
    raw_output: str = ""
    error: str | None = None
