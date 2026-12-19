"""The application services for Nudges and Sessions, behind the HTTP API."""

from __future__ import annotations

import uuid

from keelx.domain.ports import Clock, Store
from keelx.domain.wake import Nudge, NudgeMessageEmpty, Session, SessionNotFound

from .session_runner import SessionRunner
from .traders import TraderService


class NudgeService:
    def __init__(
        self, *, store: Store, clock: Clock, traders: TraderService, runner: SessionRunner
    ) -> None:
        self._store = store
        self._clock = clock
        self._traders = traders
        self._runner = runner

    def nudge(self, trader_id: str, message: str) -> Nudge:
        """Store a Nudge as pending and return at once; a Wake delivers it later."""
        self._traders.get_trader(trader_id)
        if not message.strip():
            raise NudgeMessageEmpty()
        nudge = Nudge(
            id=uuid.uuid4().hex, trader_id=trader_id, message=message, created_at=self._clock.now()
        )
        self._store.nudges.add(nudge)
        self._runner.notify()
        return nudge


class SessionService:
    def __init__(self, *, store: Store, traders: TraderService) -> None:
        self._store = store
        self._traders = traders

    def list_for_trader(self, trader_id: str) -> list[Session]:
        self._traders.get_trader(trader_id)
        return self._store.sessions.list_for_trader(trader_id)

    def get(self, session_id: str) -> Session:
        session = self._store.sessions.get(session_id)
        if session is None:
            raise SessionNotFound(session_id)
        return session
