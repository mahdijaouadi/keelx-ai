"""The application service for Dreams: queued by hand, behind the HTTP API, or
weekly, at the `[dream]` day and time of each Trader's `trader.toml`.

A queued Dream waits for its Trader's single session slot, like a Wake (see
`session_runner`). A Trader has at most one Dream queued: queuing another
returns that one. A weekly Dream is queued only when the salient log has new
entries since the last Dream; otherwise its time is skipped. While a Dream
runs, the weekly check waits for it to end, so it counts only what that Dream
left. Weekly times that
pass while keelx is stopped are caught up once, at the next look, but never
from before the Trader was created.

In the server, `start()` runs a loop on a background thread that looks every
minute. Tests advance the FakeClock and call `queue_due()` instead.
"""

from __future__ import annotations

import logging
import threading
import uuid
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from keelx.domain.ports import Clock, Store
from keelx.domain.wake import Session

from .salient import read_new_salient
from .session_runner import SessionRunner
from .trader_config import load_trader_config
from .traders import TraderService

logger = logging.getLogger("keelx.dreams")

DREAM_TIMEZONE = ZoneInfo("America/New_York")

_POLL_SECONDS = 60.0


def latest_dream_time(now: datetime, day: int, at: time) -> datetime:
    """The last weekly Dream time, on weekday `day` at `at` in New York, at or before `now`."""
    local = now.astimezone(DREAM_TIMEZONE)
    date = local.date() - timedelta(days=(local.weekday() - day) % 7)
    slot = datetime.combine(date, at, tzinfo=DREAM_TIMEZONE)
    return slot if slot <= now else slot - timedelta(days=7)


class DreamService:
    def __init__(
        self, *, store: Store, clock: Clock, traders: TraderService, runner: SessionRunner
    ) -> None:
        self._store = store
        self._clock = clock
        self._traders = traders
        self._runner = runner
        self._stopping = threading.Event()
        self._loop: threading.Thread | None = None

    def request(self, trader_id: str) -> Session:
        """Queue a Dream now, whether or not the salient log has new entries."""
        self._traders.get_trader(trader_id)
        dream = self._store.dreams.queue(self._new(trader_id))
        self._runner.notify()
        return dream

    def queue_due(self) -> list[Session]:
        """Queue each Trader's weekly Dream that came due, if it has new salient entries."""
        queued: list[Session] = []
        now = self._clock.now()
        for trader in self._traders.list_traders():
            try:
                dream = self._queue_if_due(trader.id, trader.created_at, now)
            except Exception:  # One Trader's broken config must not stop the others' Dreams.
                logger.exception("Could not check the weekly Dream of Trader %s", trader.id)
                continue
            if dream is not None:
                queued.append(dream)
        if queued:
            self._runner.notify()
        return queued

    def start(self) -> None:
        self._stopping.clear()
        self._loop = threading.Thread(target=self._run_loop, name="keelx-dreams", daemon=True)
        self._loop.start()

    def stop(self) -> None:
        self._stopping.set()
        if self._loop is not None:
            self._loop.join()
            self._loop = None

    def _queue_if_due(self, trader_id: str, created_at: datetime, now: datetime) -> Session | None:
        folder = self._traders.folder_of(trader_id)
        config = load_trader_config(folder)
        slot = latest_dream_time(now, config.dream_day, config.dream_time)
        state = self._store.dreams.state(trader_id)
        if slot <= created_at or (state.last_slot is not None and slot <= state.last_slot):
            return None
        running = self._store.sessions.running_for(trader_id)
        if running is not None and running.kind == "dream":
            # Look again once it ends: it may take in every entry there is now.
            return None
        if not read_new_salient(folder, state.salient_offset).has_entries:
            logger.info("Skipping the weekly Dream of Trader %s: no new salient entries", trader_id)
            self._store.dreams.skip_slot(trader_id, slot)
            return None
        return self._store.dreams.queue(self._new(trader_id), slot=slot)

    def _new(self, trader_id: str) -> Session:
        return Session(
            id=uuid.uuid4().hex,
            trader_id=trader_id,
            kind="dream",
            status="queued",
            started_at=self._clock.now(),
        )

    def _run_loop(self) -> None:
        while not self._stopping.is_set():
            try:
                self.queue_due()
            except Exception:
                logger.exception("Could not queue due Dreams")
            self._stopping.wait(_POLL_SECONDS)
