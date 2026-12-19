"""The HTTP call shared by the Alpaca adapters: a GET with one Trader's keys."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any

from keelx.domain.trader import AlpacaCredentials


# Every Trader trades on a paper account.
PAPER_URL = "https://paper-api.alpaca.markets"


class AlpacaError(Exception):
    pass


def alpaca_get(
    base_url: str,
    credentials: AlpacaCredentials,
    path: str,
    query: dict[str, str] | None = None,
    *,
    timeout: float,
) -> Any:
    url = base_url.rstrip("/") + path
    if query:
        url += "?" + urllib.parse.urlencode(query)
    request = urllib.request.Request(
        url,
        headers={
            "APCA-API-KEY-ID": credentials.api_key,
            "APCA-API-SECRET-KEY": credentials.secret_key,
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500]
        raise AlpacaError(f"Alpaca answered {exc.code} on {path}: {detail}") from None
    except (urllib.error.URLError, TimeoutError) as exc:
        raise AlpacaError(f"Alpaca could not be reached on {path}: {exc}") from None


def timestamp(raw: str) -> datetime:
    # Alpaca may give nanoseconds; Python keeps the first six digits.
    return datetime.fromisoformat(raw).astimezone(timezone.utc)


def iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
