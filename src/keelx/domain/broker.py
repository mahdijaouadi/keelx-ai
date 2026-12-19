"""What the Broker port reports about a Trader's brokerage account."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal

PositionSide = Literal["long", "short"]
OrderSide = Literal["buy", "sell"]


@dataclass(frozen=True)
class Account:
    equity: Decimal
    cash: Decimal
    buying_power: Decimal


@dataclass(frozen=True)
class Position:
    symbol: str
    qty: Decimal
    side: PositionSide
    avg_entry_price: Decimal
    market_value: Decimal
    unrealized_pl: Decimal


@dataclass(frozen=True)
class Order:
    id: str
    symbol: str
    side: OrderSide
    type: str
    status: str
    created_at: datetime
    qty: Decimal | None = None
    notional: Decimal | None = None
    filled_qty: Decimal = Decimal(0)
    filled_avg_price: Decimal | None = None
    limit_price: Decimal | None = None
    stop_price: Decimal | None = None
