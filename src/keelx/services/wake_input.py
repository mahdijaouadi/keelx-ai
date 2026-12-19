"""Assembles a Wake's first user message.

The parts come in a fixed order, the most stable first, to benefit from prompt
caching (the account changes with every Wake, so the cache mostly helps with
the persona):

1. persona
2. account and open positions
3. notes
4. wiki index
5. active Alarms
6. Wake reason
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

from keelx.domain.alarm import Alarm, Firing
from keelx.domain.broker import Account, Position
from keelx.domain.wake import Nudge, WakeBatch


@dataclass(frozen=True)
class Brokerage:
    """The Trader's account and open positions, as the Broker reported them."""

    account: Account
    positions: list[Position]


@dataclass(frozen=True)
class BrokerageUnavailable:
    """The Broker could not be reached, or no keys are stored: the Wake goes on without it."""

    reason: str


def build_wake_input(
    folder: Path,
    batch: WakeBatch,
    now: datetime,
    *,
    brokerage: Brokerage | BrokerageUnavailable,
    active_alarms: list[Alarm],
) -> str:
    """The Wake reason lists each Nudge and Firing with its time and age, oldest first."""
    items: list[tuple[datetime, str]] = [
        (n.created_at, _nudge_reason(n, now)) for n in batch.nudges
    ] + [(f.fired_at, _firing_reason(f, now)) for f in batch.firings]
    reasons = "\n".join(reason for _, reason in sorted(items, key=lambda item: item[0]))
    return "\n\n".join(
        [
            _read(folder / "persona.md"),
            _brokerage(brokerage),
            "# Your notes (notes.md)\n\n" + _read(folder / "notes.md"),
            "# Your wiki index (wiki/index.md)\n\n" + _read(folder / "wiki" / "index.md"),
            _active_alarms(active_alarms),
            f"# Why you are awake\n\nIt is now {_time(now)}.\n\n{reasons}",
        ]
    )


def _brokerage(brokerage: Brokerage | BrokerageUnavailable) -> str:
    if isinstance(brokerage, BrokerageUnavailable):
        return f"# Your account\n\nUnavailable: {brokerage.reason}"
    account = brokerage.account
    positions = (
        "\n".join(_position(p) for p in brokerage.positions) or "No open positions."
    )
    return (
        "# Your account\n\n"
        f"Equity {_money(account.equity)}, cash {_money(account.cash)}, "
        f"buying power {_money(account.buying_power)}.\n\n"
        f"## Open positions\n\n{positions}"
    )


def _position(position: Position) -> str:
    return (
        f"- {position.symbol}: {_number(position.qty)} shares {position.side}, "
        f"average entry {_money(position.avg_entry_price)}, "
        f"market value {_money(position.market_value)}, "
        f"unrealized P/L {_money(position.unrealized_pl, signed=True)}"
    )


def _active_alarms(alarms: list[Alarm]) -> str:
    lines = [
        f"- {alarm.kind} Alarm {alarm.id}, {_condition(alarm)}"
        + (f", with your note:\n{_indent(alarm.note)}" if alarm.note else "")
        for alarm in alarms
    ]
    return "# Your active Alarms\n\n" + ("\n".join(lines) or "None.")


def _condition(alarm: Alarm) -> str:
    if alarm.price is not None:
        return f"when {alarm.price.describe()}"
    assert alarm.fire_at is not None, "a time Alarm"
    return f"due {_time(alarm.fire_at)}"


def _money(amount: Decimal, *, signed: bool = False) -> str:
    sign = "-" if amount < 0 else ("+" if signed and amount > 0 else "")
    return f"{sign}${abs(amount):,.2f}"


def _number(amount: Decimal) -> str:
    return f"{amount.normalize():f}"


def _nudge_reason(nudge: Nudge, now: datetime) -> str:
    return (
        f"- Nudge from your operator, sent {_time(nudge.created_at)} "
        f"({_age(now - nudge.created_at)}):\n{_indent(nudge.message)}"
    )


def _firing_reason(firing: Firing, now: datetime) -> str:
    reached = f" ({firing.price.describe()})" if firing.price is not None else ""
    reason = (
        f"- Your {firing.kind} Alarm {firing.alarm_id}{reached} fired {_time(firing.fired_at)} "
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
