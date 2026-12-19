"""Nudges, and the Sessions that deliver them, with Firings, as Wakes."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from .alarm import Firing

SessionKind = Literal["wake"]
SessionStatus = Literal["running", "finished"]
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
class Session:
    """One run of a Trader. A Wake session delivers a batch of Nudges and Firings.

    `outcome`, `final_reply`, `error` and `ended_at` are set when it finishes.
    A failed or timed-out session's batch is dropped, not retried.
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


@dataclass(frozen=True)
class WakeBatch:
    """Everything pending for a Trader when its Wake session starts, each
    oldest first."""

    nudges: tuple[Nudge, ...] = ()
    firings: tuple[Firing, ...] = ()
