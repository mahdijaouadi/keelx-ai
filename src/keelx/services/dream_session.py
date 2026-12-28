"""What keelx does around a Dream session: its input, and the wiki rollback.

Before the Dream, the Trader's `wiki/` is copied aside, outside its folder:

    backups/<trader_id>/<session_id>/wiki/

A Dream that succeeds discards the copy and advances the salient offset. One
that fails, times out or is cut off by a server stop gets its copy restored, and
the offset stays, so the next Dream redoes the work. A copy that cannot be
restored is kept, and logged, for the operator.
"""

from __future__ import annotations

import logging
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from keelx.domain.broker import Order
from keelx.domain.ports import Broker, SecretStore, Store
from keelx.domain.wake import Session

from .dream_input import OrdersUnavailable, TranscriptLocation, build_dream_input
from .salient import read_new_salient
from .traders import TraderService
from .transcripts import TranscriptFiles

logger = logging.getLogger("keelx.dreams")

WIKI = "wiki"


@dataclass(frozen=True)
class PreparedDream:
    session: Session
    input_message: str
    # The salient offset to store if the Dream succeeds.
    salient_end: int


class DreamSessions:
    def __init__(
        self,
        *,
        store: Store,
        broker: Broker,
        secrets: SecretStore,
        traders: TraderService,
        transcripts: TranscriptFiles,
        backups_dir: Path,
    ) -> None:
        self._store = store
        self._broker = broker
        self._secrets = secrets
        self._traders = traders
        self._transcripts = transcripts
        self._backups_dir = backups_dir

    def prepare(self, session: Session) -> PreparedDream:
        """Copy the wiki aside and assemble the Dream's input."""
        folder = self._traders.folder_of(session.trader_id)
        state = self._store.dreams.state(session.trader_id)
        since = state.last_dream_at or self._traders.get_trader(session.trader_id).created_at
        salient = read_new_salient(folder, state.salient_offset)
        # The Dream reads it, even before the Trader's first session: a harness
        # may refuse a missing folder.
        self._transcripts.sessions_folder(session.trader_id).mkdir(parents=True, exist_ok=True)
        self._back_up(session)
        try:
            message = build_dream_input(
                folder,
                new_salient=salient.text,
                since=since,
                now=session.started_at,
                transcripts=self._transcripts_since(session, since),
                orders=self._orders(session, since),
            )
        except BaseException:
            self._discard(session)
            raise
        return PreparedDream(session, message, salient.end)

    def conclude(self, prepared: PreparedDream, finished: Session) -> None:
        """Record the Dream's end: keep its wiki and advance the offset if it
        succeeded, or restore the wiki from before it."""
        if finished.outcome == "succeeded":
            # If this fails the Dream stays recorded as running, and the next
            # start's recovery restores the wiki.
            self._store.dreams.finish(finished, salient_offset=prepared.salient_end)
            self._discard(finished)
        else:
            self.restore(finished)
            self._store.dreams.finish(finished, salient_offset=None)

    def restore(self, session: Session) -> None:
        """Put back the wiki from before the Dream, if a copy was made. Never
        raises: a copy that cannot be restored is kept for the operator."""
        backup = self._backup_of(session)
        if not backup.is_dir():
            return
        wiki = self._traders.folder_of(session.trader_id) / WIKI
        try:
            _replace_tree(backup / WIKI, wiki)
        except Exception:
            logger.exception(
                "Could not restore the wiki of Trader %s after Dream %s: the copy is kept in %s",
                session.trader_id,
                session.id,
                backup,
            )
            return
        self._discard(session)
        logger.warning(
            "Restored the wiki of Trader %s from before Dream %s", session.trader_id, session.id
        )

    def _backup_of(self, session: Session) -> Path:
        return self._backups_dir / session.trader_id / session.id

    def _back_up(self, session: Session) -> None:
        wiki = self._traders.folder_of(session.trader_id) / WIKI
        backup = self._backup_of(session)
        if backup.exists():
            shutil.rmtree(backup)
        # Made in a staging folder, so a half-made copy is never restored.
        staging = backup.with_name(backup.name + ".copying")
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True)
        try:
            if wiki.is_dir():  # A missing wiki is restored as missing.
                shutil.copytree(wiki, staging / WIKI, symlinks=True)
            staging.rename(backup)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise

    def _discard(self, session: Session) -> None:
        backup = self._backup_of(session)
        try:
            shutil.rmtree(backup)
        except FileNotFoundError:
            pass
        except Exception:
            logger.exception("Could not delete the wiki copy %s", backup)

    def _transcripts_since(self, session: Session, since: datetime) -> list[TranscriptLocation]:
        locations: list[TranscriptLocation] = []
        for wake in self._store.sessions.list_for_trader(session.trader_id):
            if wake.kind != "wake" or wake.status != "finished" or wake.started_at < since:
                continue
            path = self._transcripts.normalized_path(wake.trader_id, wake.id)
            if path.is_file() and wake.outcome is not None:
                locations.append(TranscriptLocation(wake.id, wake.started_at, wake.outcome, path))
        return locations

    def _orders(self, session: Session, since: datetime) -> list[Order] | OrdersUnavailable:
        credentials = self._secrets.load_alpaca(session.trader_id)
        if credentials is None:
            return OrdersUnavailable("no Alpaca keys are stored for this Trader")
        try:
            return self._broker.orders(credentials, since, session.started_at)
        except Exception as exc:  # A Broker outage must not stop the Dream.
            logger.warning(
                "Could not read the orders of Trader %s for Dream %s",
                session.trader_id,
                session.id,
                exc_info=True,
            )
            return OrdersUnavailable(f"the broker could not be reached ({type(exc).__name__})")


def _replace_tree(source: Path, target: Path) -> None:
    """Make `target` a copy of `source`, or remove it if `source` is missing.
    The new copy is made beside it first, so a failure leaves `target` whole."""
    staging = target.with_name(target.name + ".restoring")
    trash = target.with_name(target.name + ".replaced")
    for leftover in (staging, trash):
        if leftover.exists():
            shutil.rmtree(leftover)
    if source.is_dir():
        shutil.copytree(source, staging, symlinks=True)
    if target.exists():
        target.rename(trash)
    if staging.exists():
        staging.rename(target)
    shutil.rmtree(trash, ignore_errors=True)
