"""Assembles a Wake's first user message.

Stable parts come first to benefit from prompt caching. This first version
holds the persona, the notes and the Wake reason; the account, positions,
wiki index and active Alarms come with later tickets.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from keelx.domain.alarm import Firing
from keelx.domain.wake import Nudge, WakeBatch


def build_wake_input(folder: Path, batch: WakeBatch, now: datetime) -> str:
    """The Wake reason lists each Nudge and Firing with its time and age, oldest first."""
    items: list[tuple[datetime, str]] = [
        (n.created_at, _nudge_reason(n, now)) for n in batch.nudges
    ] + [(f.fired_at, _firing_reason(f, now)) for f in batch.firings]
    reasons = "\n".join(reason for _, reason in sorted(items, key=lambda item: item[0]))
    return "\n\n".join(
        [
            _read(folder / "persona.md"),
            "# Your notes (notes.md)\n\n" + _read(folder / "notes.md"),
            f"# Why you are awake\n\nIt is now {_time(now)}.\n\n{reasons}",
        ]
    )


def _nudge_reason(nudge: Nudge, now: datetime) -> str:
    return (
        f"- Nudge from your operator, sent {_time(nudge.created_at)} "
        f"({_age(now - nudge.created_at)}):\n{_indent(nudge.message)}"
    )


def _firing_reason(firing: Firing, now: datetime) -> str:
    reason = (
        f"- Your {firing.kind} Alarm {firing.alarm_id} fired {_time(firing.fired_at)} "
        f"({_age(now - firing.fired_at)})"
    )
    return reason + (f", with your note:\n{_indent(firing.note)}" if firing.note else ".")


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
