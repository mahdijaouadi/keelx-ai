"""Broker adapter for Alpaca's Trading API (REST), on paper accounts.

Each call uses the keys it is given, so every Trader reads its own account.
Not covered by tests: check it by hand against a paper account.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, cast

from keelx.domain.broker import Account, Order, OrderSide, Position, PositionSide
from keelx.domain.trader import AlpacaCredentials

from .alpaca_http import PAPER_URL, alpaca_get, iso, timestamp

# The most orders Alpaca returns in one page.
_PAGE_SIZE = 500
# How much wider than the creation-time window the submission-time query is.
_WINDOW_MARGIN = timedelta(hours=1)
_PAGE_OVERLAP = timedelta(seconds=1)


class AlpacaBroker:
    def __init__(self, base_url: str = PAPER_URL, timeout_seconds: float = 15) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_seconds

    def account(self, credentials: AlpacaCredentials) -> Account:
        data = self._get(credentials, "/v2/account")
        return Account(
            equity=Decimal(data["equity"]),
            cash=Decimal(data["cash"]),
            buying_power=Decimal(data["buying_power"]),
        )

    def positions(self, credentials: AlpacaCredentials) -> list[Position]:
        positions = [
            Position(
                symbol=p["symbol"],
                # Alpaca gives a short position a negative quantity; its side says short.
                qty=abs(Decimal(p["qty"])),
                side=cast(PositionSide, p["side"]),
                avg_entry_price=Decimal(p["avg_entry_price"]),
                market_value=Decimal(p["market_value"]),
                unrealized_pl=Decimal(p["unrealized_pl"]),
            )
            for p in self._get(credentials, "/v2/positions")
        ]
        return sorted(positions, key=lambda p: p.symbol)

    def orders(
        self, credentials: AlpacaCredentials, start: datetime, end: datetime
    ) -> list[Order]:
        """Alpaca filters on submission time, with exclusive bounds, while this
        port asks for creation time: ask for a wider window, then keep the
        orders created within [start, end)."""
        found: dict[str, Order] = {}
        after = start - _WINDOW_MARGIN
        until = end + _WINDOW_MARGIN
        while True:
            page = self._get(
                credentials,
                "/v2/orders",
                {
                    "status": "all",
                    "after": iso(after),
                    "until": iso(until),
                    "direction": "asc",
                    "limit": str(_PAGE_SIZE),
                },
            )
            new = 0
            for raw in page:
                order = _order(raw)
                if order.id not in found:
                    new += 1
                found[order.id] = order
            if len(page) < _PAGE_SIZE or new == 0:
                break
            # `after` is exclusive: restart a little before the last order of
            # this page, so orders sharing its timestamp are not skipped. The
            # repeats are dropped by ID.
            last = page[-1]
            after = timestamp(last.get("submitted_at") or last["created_at"]) - _PAGE_OVERLAP
        return sorted(
            (o for o in found.values() if start <= o.created_at < end),
            key=lambda o: o.created_at,
        )

    def _get(
        self, credentials: AlpacaCredentials, path: str, query: dict[str, str] | None = None
    ) -> Any:
        return alpaca_get(self._base_url, credentials, path, query, timeout=self._timeout)


def _order(raw: dict[str, Any]) -> Order:
    return Order(
        id=raw["id"],
        symbol=raw["symbol"],
        side=cast(OrderSide, raw["side"]),
        type=raw.get("type") or raw.get("order_type") or "",
        status=raw["status"],
        created_at=timestamp(raw["created_at"]),
        qty=_decimal(raw.get("qty")),
        notional=_decimal(raw.get("notional")),
        filled_qty=_decimal(raw.get("filled_qty")) or Decimal(0),
        filled_avg_price=_decimal(raw.get("filled_avg_price")),
        limit_price=_decimal(raw.get("limit_price")),
        stop_price=_decimal(raw.get("stop_price")),
    )


def _decimal(raw: str | None) -> Decimal | None:
    return Decimal(raw) if raw not in (None, "") else None
