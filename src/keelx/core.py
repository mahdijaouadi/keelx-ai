"""The application core: services wired to ports.

The web adapter builds it with real adapters; tests build it with fakes and a
SQLite database in a temp folder.
"""

from __future__ import annotations

from dataclasses import dataclass

from keelx.adapters.outbound.file_secrets import FileSecretStore
from keelx.adapters.outbound.sqlite_store import SqliteStore
from keelx.config.settings import Settings
from keelx.domain.ports import Clock, SecretStore, Store
from keelx.services.traders import TraderService


@dataclass
class Core:
    settings: Settings
    store: Store
    secrets: SecretStore
    traders: TraderService


def build_core(settings: Settings, *, clock: Clock) -> Core:
    for folder in (settings.data_dir, settings.traders_dir, settings.secrets_dir, settings.logs_dir):
        folder.mkdir(parents=True, exist_ok=True)
    store = SqliteStore.from_url(settings.resolved_database_url)
    secrets = FileSecretStore(settings.secrets_dir)
    return Core(
        settings=settings,
        store=store,
        secrets=secrets,
        traders=TraderService(
            store=store, secrets=secrets, clock=clock, traders_dir=settings.traders_dir
        ),
    )
