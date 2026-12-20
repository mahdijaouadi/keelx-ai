"""How times and amounts read in the messages keelx writes to a Trader."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from pathlib import Path


def read_or_missing(path: Path) -> str:
    """A file of the Trader's folder as it goes into a message, or `(missing)`."""
    return path.read_text(encoding="utf-8").strip() if path.is_file() else "(missing)"


def time_text(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%d %H:%M %Z").strip()


def money(amount: Decimal, *, signed: bool = False) -> str:
    sign = "-" if amount < 0 else ("+" if signed and amount > 0 else "")
    return f"{sign}${abs(amount):,.2f}"


def number(amount: Decimal) -> str:
    return f"{amount.normalize():f}"
