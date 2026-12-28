"""MarketData adapter for Alpaca: REST, free IEX feed, polling only.

Bars come from the Market Data API; the calendar from the Trading API of the
paper account. Each call uses the keys it is given, so every Trader polls with
its own keys and its own rate limit.
Not covered by tests: check it by hand against a paper account.
"""

from __future__ import annotations

from datetime import date, datetime, time
from decimal import Decimal
from zoneinfo import ZoneInfo

from keelx.domain.market import Bar, MarketDay
from keelx.domain.trader import AlpacaCredentials

from .alpaca_http import PAPER_URL, alpaca_get, iso, timestamp

DATA_URL = "https://data.alpaca.markets"
# The calendar gives session times in New York time.
_NEW_YORK = ZoneInfo("America/New_York")
# The most bars Alpaca returns in one page.
_PAGE_SIZE = 10_000


class AlpacaMarketData:
    def __init__(
        self,
        data_url: str = DATA_URL,
        trading_url: str = PAPER_URL,
        timeout_seconds: float = 15,
    ) -> None:
        self._data_url = data_url
        self._trading_url = trading_url
        self._timeout = timeout_seconds

    def bars(
        self, credentials: AlpacaCredentials, symbol: str, start: datetime, end: datetime
    ) -> list[Bar]:
        bars: list[Bar] = []
        page_token: str | None = None
        while True:
            query = {
                "timeframe": "5Min",
                "start": iso(start),
                "end": iso(end),
                "feed": "iex",
                "adjustment": "raw",
                "sort": "asc",
                "limit": str(_PAGE_SIZE),
            }
            if page_token:
                query["page_token"] = page_token
            data = alpaca_get(
                self._data_url,
                credentials,
                f"/v2/stocks/{symbol}/bars",
                query,
                timeout=self._timeout,
            )
            bars += [
                Bar(
                    time=timestamp(raw["t"]),
                    open=Decimal(str(raw["o"])),
                    high=Decimal(str(raw["h"])),
                    low=Decimal(str(raw["l"])),
                    close=Decimal(str(raw["c"])),
                )
                # `bars` is null when there are none.
                for raw in data.get("bars") or []
            ]
            page_token = data.get("next_page_token")
            if not page_token:
                break
        # Alpaca's `end` is inclusive; this port's is not.
        return sorted((b for b in bars if start <= b.time < end), key=lambda b: b.time)

    def calendar(self, credentials: AlpacaCredentials, start: date, end: date) -> list[MarketDay]:
        days = alpaca_get(
            self._trading_url,
            credentials,
            "/v2/calendar",
            {"start": start.isoformat(), "end": end.isoformat()},
            timeout=self._timeout,
        )
        return [
            MarketDay(
                date=day,
                open=_new_york(day, raw["open"]),
                close=_new_york(day, raw["close"]),
            )
            for raw in days
            for day in [date.fromisoformat(raw["date"])]
        ]


def _new_york(day: date, clock_time: str) -> datetime:
    return datetime.combine(day, time.fromisoformat(clock_time), tzinfo=_NEW_YORK)
