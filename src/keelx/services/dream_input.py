"""Assembles a Dream's first user message, the same under any harness:

1. the Trader's Dream instructions (`dream.md`)
2. the salient entries added since the last Dream
3. where the keelx transcripts of the Trader's sessions since then are
4. its orders and fills since then, from the Broker
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from keelx.domain.broker import Order
from keelx.domain.wake import SessionOutcome

from .formatting import money, number, read_or_missing, time_text


@dataclass(frozen=True)
class TranscriptLocation:
    session_id: str
    started_at: datetime
    outcome: SessionOutcome
    path: Path


@dataclass(frozen=True)
class OrdersUnavailable:
    """The Broker could not be reached, or no keys are stored: the Dream goes on without it."""

    reason: str


def build_dream_input(
    folder: Path,
    *,
    new_salient: str,
    since: datetime,
    now: datetime,
    transcripts: list[TranscriptLocation],
    orders: list[Order] | OrdersUnavailable,
) -> str:
    return "\n\n".join(
        [
            read_or_missing(folder / "dream.md"),
            f"It is now {time_text(now)}. Below is what happened since "
            f"{time_text(since)}, when your last Dream started (or, before your "
            "first Dream, when you were created).",
            "# New salient entries (salient.md)\n\n" + (new_salient.strip() or "None."),
            "# Session transcripts\n\n"
            "Each file is the keelx transcript of one session, in JSON. Read the "
            "ones you need to check the salient entries.\n\n"
            + ("\n".join(_transcript(t) for t in transcripts) or "None."),
            "# Orders and fills\n\n" + _orders(orders),
        ]
    )


def _transcript(location: TranscriptLocation) -> str:
    return (
        f"- {location.path} (session {location.session_id}, "
        f"started {time_text(location.started_at)}, {location.outcome})"
    )


def _orders(orders: list[Order] | OrdersUnavailable) -> str:
    if isinstance(orders, OrdersUnavailable):
        return f"Unavailable: {orders.reason}"
    return "\n".join(_order(o) for o in orders) or "None."


def _order(order: Order) -> str:
    size = (
        f"{number(order.qty)} shares"
        if order.qty is not None
        else f"{money(order.notional)} worth"
        if order.notional is not None
        else "an unknown size"
    )
    prices = "".join(
        f", {name} {money(price)}"
        for name, price in (("limit", order.limit_price), ("stop", order.stop_price))
        if price is not None
    )
    filled = (
        f"filled {number(order.filled_qty)} at {money(order.filled_avg_price)}"
        if order.filled_qty and order.filled_avg_price is not None
        else "nothing filled"
    )
    return (
        f"- {time_text(order.created_at)}: {order.type} {order.side} {size} of "
        f"{order.symbol}{prices}, {order.status}, {filled} (order {order.id})"
    )
