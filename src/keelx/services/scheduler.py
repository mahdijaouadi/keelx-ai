"""The Scheduler: fires each time Alarm at its exact time.

A due Alarm becomes a pending Firing that carries the Alarm's scheduled time,
and the session runner delivers it in the Trader's next Wake, like a Nudge.
An Alarm whose expiry has passed by the time it is looked at (for example
after the server was stopped) is dropped without firing.

In the server, `start()` runs a loop on a background thread that sleeps until
the next Alarm is due, or until the Alarms change. Tests advance the FakeClock
and call `fire_due()` instead.
"""

from __future__ import annotations

import logging
import threading
import uuid
from datetime import timedelta

from keelx.domain.alarm import Firing
from keelx.domain.ports import Clock, Store

from .session_runner import SessionRunner

logger = logging.getLogger("keelx.scheduler")

# The loop looks again at least this often, so a wrong or changed system clock
# never delays an Alarm by long.
_MAX_SLEEP = timedelta(seconds=30)


class Scheduler:
    def __init__(self, *, store: Store, clock: Clock, runner: SessionRunner) -> None:
        self._store = store
        self._clock = clock
        self._runner = runner
        self._changed = threading.Event()
        self._stopping = threading.Event()
        self._loop: threading.Thread | None = None

    def fire_due(self) -> list[Firing]:
        """Fire every Alarm due now, or drop it if it has expired."""
        now = self._clock.now()
        fired: list[Firing] = []
        for alarm in self._store.alarms.due(now):
            if alarm.expires_at is not None and alarm.expires_at <= now:
                if self._store.alarms.expire(alarm.id):
                    logger.info("Alarm %s of Trader %s expired unfired", alarm.id, alarm.trader_id)
                continue
            firing = Firing(
                id=uuid.uuid4().hex,
                trader_id=alarm.trader_id,
                alarm_id=alarm.id,
                kind=alarm.kind,
                fired_at=alarm.fire_at,
                note=alarm.note,
            )
            # False if it was cancelled meanwhile: then it must not fire.
            if self._store.alarms.fire(firing):
                fired.append(firing)
        if fired:
            self._runner.notify()
        return fired

    def notify(self) -> None:
        """The Alarms changed: work out the next due time again."""
        self._changed.set()

    def start(self) -> None:
        """Fire what is already due, then start the background loop."""
        try:
            self.fire_due()
        except Exception:  # The loop retries: a bad Alarm must not stop keelx starting.
            logger.exception("Could not fire due Alarms at startup")
        self._stopping.clear()
        self._loop = threading.Thread(target=self._run_loop, name="keelx-scheduler", daemon=True)
        self._loop.start()

    def stop(self) -> None:
        self._stopping.set()
        self.notify()
        if self._loop is not None:
            self._loop.join()
            self._loop = None

    def _run_loop(self) -> None:
        failed = False
        while not self._stopping.is_set():
            # After a failure, back off instead of retrying an overdue Alarm in a tight loop.
            wait = _MAX_SLEEP.total_seconds() if failed else self._seconds_to_next()
            self._changed.wait(wait)
            self._changed.clear()
            if self._stopping.is_set():
                return
            try:
                self.fire_due()
                failed = False
            except Exception:
                logger.exception("Could not fire due Alarms")
                failed = True

    def _seconds_to_next(self) -> float:
        try:
            next_at = self._store.alarms.next_fire_at()
        except Exception:
            logger.exception("Could not read the next Alarm time")
            next_at = None
        wait = _MAX_SLEEP if next_at is None else min(next_at - self._clock.now(), _MAX_SLEEP)
        return max(wait.total_seconds(), 0.0)
