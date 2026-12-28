"""The Watcher: checks each Trader's price Alarms against 5-minute bars.

It ticks each Trader on its own: at the `price_check_interval_minutes` of the
Trader's `trader.toml`, and only while the market is open, by the market
calendar. A Trader with no active price Alarm costs no market data call.

On a tick, for each active price Alarm of the Trader, it fetches the bars that
start at the Alarm's Checkpoint or later. The first bar whose high (up) or low
(down) reaches the level produces a Firing timestamped with that bar's time, so
a cross that reverses before the next tick still fires. Otherwise the
Checkpoint advances to the start of the last bar fetched: that bar may still
have been in progress, so it is scanned again on the next tick, and no earlier
bar is. A bar the provider had not yet published starts after it, so it is not
skipped either. A new Alarm's Checkpoint is the moment it was set: price moves
before then never fire it, and its first bar is the next full one.

At startup, `catch_up()` scans every active price Alarm once, market open or
not, so crosses that happened while keelx was stopped are found.

In the server, `start()` runs a loop on a background thread. Tests advance the
FakeClock and call `tick_due()` instead.
"""

from __future__ import annotations

import logging
import threading
import uuid
from datetime import UTC, date, datetime, timedelta

from keelx.domain.alarm import Alarm, Firing
from keelx.domain.market import MarketDay
from keelx.domain.ports import Clock, MarketData, SecretStore, Store
from keelx.domain.trader import AlpacaCredentials

from .session_runner import SessionRunner
from .trader_config import load_trader_config
from .traders import TraderService

logger = logging.getLogger("keelx.watcher")

# How often the loop looks for Traders due a tick. Ticks keep their cadence:
# a late look does not push the next tick back.
_POLL_SECONDS = 10.0


class Watcher:
    def __init__(
        self,
        *,
        store: Store,
        clock: Clock,
        market_data: MarketData,
        secrets: SecretStore,
        traders: TraderService,
        runner: SessionRunner,
    ) -> None:
        self._store = store
        self._clock = clock
        self._market_data = market_data
        self._secrets = secrets
        self._traders = traders
        self._runner = runner
        # When each Trader's last tick was due. Kept in memory: after a
        # restart, each Trader ticks again as soon as the market is open.
        self._last_tick: dict[str, datetime] = {}
        # The trading days around one UTC date, fetched once a day.
        self._calendar: tuple[date, list[MarketDay]] | None = None
        self._warned_no_keys: set[str] = set()
        self._stopping = threading.Event()
        self._loop: threading.Thread | None = None

    def tick_due(self) -> list[Firing]:
        """Tick every Trader whose interval has passed, if the market is open."""
        now = self._clock.now()
        fired: list[Firing] = []
        for trader in self._store.traders.list():
            try:
                fired += self._tick_if_due(trader.id, now)
            except Exception:  # One Trader's problem must not stop the others' ticks.
                logger.exception("Could not check the price Alarms of Trader %s", trader.id)
        if fired:
            self._runner.notify()
        return fired

    def catch_up(self) -> list[Firing]:
        """At startup, scan every Trader's active price Alarms from their
        Checkpoints to now, whether or not the market is open, so a cross that
        happened while keelx was stopped fires with its bar's time. It leaves
        the tick cadence alone: if the market is open, the loop's first tick
        scans again from the advanced Checkpoints."""
        now = self._clock.now()
        fired: list[Firing] = []
        for trader in self._store.traders.list():
            try:
                alarms = self._store.alarms.active_price_alarms(trader.id)
                credentials = self._credentials_for(trader.id) if alarms else None
                if credentials is None:
                    continue
                fired += self._scan_all(credentials, alarms, now)
            except Exception:  # One Trader's problem must not stop the others' catch-up.
                logger.exception("Could not catch up the price Alarms of Trader %s", trader.id)
        if fired:
            self._runner.notify()
        return fired

    def start(self) -> None:
        self._stopping.clear()
        self._loop = threading.Thread(target=self._run_loop, name="keelx-watcher", daemon=True)
        self._loop.start()

    def stop(self) -> None:
        self._stopping.set()
        if self._loop is not None:
            self._loop.join()
            self._loop = None

    def _run_loop(self) -> None:
        while not self._stopping.is_set():
            try:
                self.tick_due()
            except Exception:
                logger.exception("Could not check price Alarms")
            self._stopping.wait(_POLL_SECONDS)

    def _tick_if_due(self, trader_id: str, now: datetime) -> list[Firing]:
        alarms = self._store.alarms.active_price_alarms(trader_id)
        if not alarms:
            return []
        interval = load_trader_config(self._traders.folder_of(trader_id)).price_check_interval
        last = self._last_tick.get(trader_id)
        if last is not None and now < last + interval:
            return []
        credentials = self._credentials_for(trader_id)
        if credentials is None:
            return []
        if not self._market_open(credentials, now):
            return []
        # Keep the cadence when this look is a little late; restart it after a gap.
        on_time = last is not None and now < last + 2 * interval
        self._last_tick[trader_id] = last + interval if last and on_time else now
        return self._scan_all(credentials, alarms, now)

    def _credentials_for(self, trader_id: str) -> AlpacaCredentials | None:
        credentials = self._secrets.load_alpaca(trader_id)
        if credentials is None and trader_id not in self._warned_no_keys:
            logger.warning("Trader %s has price Alarms but no Alpaca keys", trader_id)
            self._warned_no_keys.add(trader_id)
        return credentials

    def _scan_all(
        self, credentials: AlpacaCredentials, alarms: list[Alarm], now: datetime
    ) -> list[Firing]:
        firings = [self._scan(credentials, alarm, now) for alarm in alarms]
        return [f for f in firings if f is not None]

    def _scan(self, credentials: AlpacaCredentials, alarm: Alarm, now: datetime) -> Firing | None:
        price, checkpoint = alarm.price, alarm.checkpoint
        assert price is not None and checkpoint is not None, "a price Alarm"
        try:
            bars = self._market_data.bars(credentials, price.symbol, checkpoint, now)
        except Exception:
            logger.exception(
                "Could not fetch %s bars for Alarm %s of Trader %s",
                price.symbol,
                alarm.id,
                alarm.trader_id,
            )
            return None
        for bar in bars:
            if price.reached_in(bar):
                firing = Firing(
                    id=uuid.uuid4().hex,
                    trader_id=alarm.trader_id,
                    alarm_id=alarm.id,
                    kind=alarm.kind,
                    fired_at=bar.time,
                    note=alarm.note,
                    price=price,
                )
                # False if it was cancelled meanwhile: then it must not fire.
                return firing if self._store.alarms.fire(firing) else None
        if bars:
            self._store.alarms.advance_checkpoint(alarm.trader_id, alarm.id, bars[-1].time)
        return None

    def _market_open(self, credentials: AlpacaCredentials, now: datetime) -> bool:
        today = now.astimezone(UTC).date()
        if self._calendar is None or self._calendar[0] != today:
            days = self._market_data.calendar(
                credentials, today - timedelta(days=1), today + timedelta(days=1)
            )
            self._calendar = (today, days)
        return any(day.is_open_at(now) for day in self._calendar[1])
