"""What keelx remembers between a Trader's Dreams."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class DreamState:
    """`salient_offset` is how far into `salient.md`, in bytes, the Dreams have
    read: the salient log is append-only, so what follows it is new.
    `last_dream_at` is when the last successful Dream started; `last_slot` is
    the last weekly Dream time already handled, queued or skipped."""

    salient_offset: int = 0
    last_dream_at: datetime | None = None
    last_slot: datetime | None = None
