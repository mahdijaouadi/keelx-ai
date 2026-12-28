"""The application core: services wired to ports.

The web adapter builds it with real adapters; tests build it with fakes and a
SQLite database in a temp folder.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from keelx.adapters.outbound.file_secrets import FileSecretStore
from keelx.adapters.outbound.no_telemetry import NoTelemetry
from keelx.adapters.outbound.sqlite_store import SqliteStore
from keelx.config.settings import Settings
from keelx.domain.alarm import Firing
from keelx.domain.ports import (
    Broker,
    Clock,
    Harness,
    MarketData,
    SecretStore,
    Store,
    Telemetry,
)
from keelx.services.alarms import AlarmService
from keelx.services.dream_session import DreamSessions
from keelx.services.dreams import DreamService
from keelx.services.pauses import PauseService
from keelx.services.scheduler import Scheduler
from keelx.services.session_runner import SessionRunner
from keelx.services.traders import TraderService
from keelx.services.transcripts import TranscriptFiles
from keelx.services.wakes import NudgeService, SessionService
from keelx.services.watcher import Watcher

logger = logging.getLogger("keelx.startup")


@dataclass
class Core:
    settings: Settings
    store: Store
    secrets: SecretStore
    traders: TraderService
    nudges: NudgeService
    sessions: SessionService
    pauses: PauseService
    alarms: AlarmService
    dreams: DreamService
    scheduler: Scheduler
    watcher: Watcher
    runner: SessionRunner
    transcripts: TranscriptFiles
    telemetry: Telemetry

    def catch_up(self) -> list[Firing]:
        """Fire what came due while keelx was stopped: overdue time Alarms with
        their original times, and price crosses found from each Checkpoint.
        Run it before the session runner starts, so each Trader gets all of
        its missed Firings in one Wake."""
        fired: list[Firing] = []
        # What fails here is retried by the Scheduler and Watcher loops: it
        # must not stop keelx starting.
        try:
            fired += self.scheduler.fire_due()
        except Exception:
            logger.exception("Could not fire overdue time Alarms at startup")
        try:
            fired += self.watcher.catch_up()
        except Exception:
            logger.exception("Could not catch up price Alarms at startup")
        return fired


def build_core(
    settings: Settings,
    *,
    clock: Clock,
    harness: Harness,
    broker: Broker,
    market_data: MarketData,
    telemetry: Telemetry | None = None,
) -> Core:
    telemetry = telemetry or NoTelemetry()
    for folder in (
        settings.data_dir,
        settings.traders_dir,
        settings.secrets_dir,
        settings.logs_dir,
        settings.backups_dir,
    ):
        folder.mkdir(parents=True, exist_ok=True)
    store = SqliteStore.from_url(settings.resolved_database_url)
    secrets = FileSecretStore(settings.secrets_dir)
    traders = TraderService(
        store=store, secrets=secrets, clock=clock, traders_dir=settings.traders_dir
    )
    transcripts = TranscriptFiles(settings.logs_dir)
    runner = SessionRunner(
        store=store,
        harness=harness,
        clock=clock,
        broker=broker,
        secrets=secrets,
        traders=traders,
        transcripts=transcripts,
        dreams=DreamSessions(
            store=store,
            broker=broker,
            secrets=secrets,
            traders=traders,
            transcripts=transcripts,
            backups_dir=settings.backups_dir,
        ),
        telemetry=telemetry,
        server_url=settings.server_url,
        max_concurrent_sessions=settings.max_concurrent_sessions,
        full_access=settings.full_access,
    )
    scheduler = Scheduler(store=store, clock=clock, runner=runner)
    return Core(
        settings=settings,
        store=store,
        secrets=secrets,
        traders=traders,
        nudges=NudgeService(store=store, clock=clock, traders=traders, runner=runner),
        sessions=SessionService(store=store, traders=traders),
        pauses=PauseService(store=store, traders=traders, runner=runner),
        alarms=AlarmService(store=store, clock=clock, traders=traders, on_change=scheduler.notify),
        dreams=DreamService(store=store, clock=clock, traders=traders, runner=runner),
        scheduler=scheduler,
        watcher=Watcher(
            store=store,
            clock=clock,
            market_data=market_data,
            secrets=secrets,
            traders=traders,
            runner=runner,
        ),
        runner=runner,
        transcripts=transcripts,
        telemetry=telemetry,
    )
