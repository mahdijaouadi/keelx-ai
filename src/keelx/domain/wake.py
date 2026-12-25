"""Nudges, and the Sessions that deliver them, with Firings, as Wakes; and Dreams."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from .alarm import Firing
from .transcript import Transcript

SessionKind = Literal["wake", "dream"]
# Only a Dream is ever queued: a Wake session starts as it is created.
SessionStatus = Literal["queued", "running", "finished"]
SessionOutcome = Literal["succeeded", "failed", "timed_out"]


class NudgeMessageEmpty(ValueError):
    def __init__(self) -> None:
        super().__init__("A Nudge needs a non-empty message")


class SessionNotFound(Exception):
    def __init__(self, session_id: str) -> None:
        super().__init__(f"Session {session_id!r} not found")
        self.session_id = session_id


@dataclass(frozen=True)
class Nudge:
    """A human message to a Trader. Pending until a Wake session takes it."""

    id: str
    trader_id: str
    message: str
    created_at: datetime


@dataclass(frozen=True)
class SessionTotals:
    """What a finished session used and did. Tokens, turns, tool calls and
    skills come from its keelx transcript; trades are the orders created in its
    Trader's account while it ran, None if the Broker could not tell."""

    input_tokens: int = 0
    output_tokens: int = 0
    cache_write_tokens: int = 0
    cache_read_tokens: int = 0
    turns: int = 0
    tool_calls: int = 0
    skills: tuple[str, ...] = ()
    trades: int | None = None

    @classmethod
    def of(cls, transcript: Transcript, *, trades: int | None) -> SessionTotals:
        usage = transcript.usage
        return cls(
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cache_write_tokens=usage.cache_write_tokens,
            cache_read_tokens=usage.cache_read_tokens,
            turns=transcript.turns,
            tool_calls=transcript.tool_calls,
            skills=transcript.skills,
            trades=trades,
        )


@dataclass(frozen=True)
class Session:
    """One run of a Trader. A Wake session delivers a batch of Nudges and
    Firings; a Dream turns new salient entries into the Trader's wiki.

    A Dream is queued first, and `started_at` holds when it was queued until it
    starts. `outcome`, `final_reply`, `error`, `ended_at` and `totals` are set
    when it finishes; a session cut off by a server stop has no totals. A
    failed or timed-out Wake's batch is dropped, not retried; a failed or
    timed-out Dream's wiki is restored, and the next Dream redoes it.
    """

    id: str
    trader_id: str
    kind: SessionKind
    status: SessionStatus
    started_at: datetime
    nudge_ids: tuple[str, ...] = ()
    firing_ids: tuple[str, ...] = ()
    outcome: SessionOutcome | None = None
    final_reply: str | None = None
    error: str | None = None
    ended_at: datetime | None = None
    totals: SessionTotals | None = None

    @property
    def duration(self) -> timedelta | None:
        return self.ended_at - self.started_at if self.ended_at else None


@dataclass(frozen=True)
class WakeBatch:
    """Everything pending for a Trader when its Wake session starts, each
    oldest first."""

    nudges: tuple[Nudge, ...] = ()
    firings: tuple[Firing, ...] = ()
