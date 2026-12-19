"""Assembles a Wake's first user message.

Stable parts come first to benefit from prompt caching. This first version
holds the persona, the notes and the Wake reason; the account, positions,
wiki index and active Alarms come with later tickets.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta
from pathlib import Path

from keelx.domain.wake import Nudge


def build_wake_input(folder: Path, nudges: Sequence[Nudge], now: datetime) -> str:
    reasons = "\n".join(
        f"- Nudge from your operator, sent {_time(n.created_at)} ({_age(now - n.created_at)}):\n"
        f"{_indent(n.message)}"
        for n in nudges
    )
    return "\n\n".join(
        [
            _read(folder / "persona.md"),
            "# Your notes (notes.md)\n\n" + _read(folder / "notes.md"),
            f"# Why you are awake\n\nIt is now {_time(now)}.\n\n{reasons}",
        ]
    )


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8").strip() if path.is_file() else "(missing)"


def _time(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%d %H:%M %Z").strip()


def _age(age: timedelta) -> str:
    minutes = max(0, int(age.total_seconds() // 60))
    if minutes < 1:
        return "just now"
    if minutes < 120:
        return f"{minutes} minute{'s' if minutes != 1 else ''} ago"
    hours = minutes // 60
    if hours < 48:
        return f"{hours} hours ago"
    return f"{hours // 24} days ago"


def _indent(text: str) -> str:
    return "\n".join("  " + line for line in text.strip().splitlines())
