"""The session runner: turns each Trader's pending Nudges and Firings into Wake
sessions, and starts its queued Dreams.

A Trader runs one session at a time, Wake or Dream: when it has both a queued
Dream and pending Nudges or Firings, whichever has waited longest goes first.
At most `max_concurrent_sessions` run at once across all Traders: a Trader
beyond the limit waits for a free slot. A paused Trader starts no session; what
arrives for it is held. Nudges and Firings that arrive while a Trader is in a
session stay pending and are delivered together in its next Wake, once the
session ends. A Wake that crashes or times out drops its batch: the failure is
recorded on the Session and logged, and nothing is retried. A Dream that does
gets its Trader's wiki restored (see `dream_session`).

In the server, `start()` runs a dispatch loop on a background thread and each
session on its own thread. Tests call `run_until_idle()` instead, which runs
sessions one after another on the calling thread.
"""

from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from typing import Any

from keelx.domain.harness import HarnessRequest, HarnessResult
from keelx.domain.ports import Broker, Clock, Harness, SecretStore, Store, Telemetry
from keelx.domain.trader import AlpacaCredentials
from keelx.domain.transcript import Transcript
from keelx.domain.wake import Session, SessionTotals, WakeBatch

from .dream_session import DreamSessions
from .trader_config import load_trader_config
from .traders import TraderService
from .transcripts import TranscriptFiles
from .wake_input import Brokerage, BrokerageUnavailable, build_wake_input

logger = logging.getLogger("keelx.sessions")

# A started session, with its batch if it is a Wake; a Dream has none.
Claimed = tuple[Session, WakeBatch | None]

# The name a session knows keelx's own MCP server by: its Alarm tools.
KEELX_MCP_SERVER = "keelx"
# The name a session knows the Alpaca MCP server by: trading and market data.
ALPACA_MCP_SERVER = "alpaca"
# Pinned, so its tools only change when keelx moves to a newer version.
ALPACA_MCP_PACKAGE = "alpaca-mcp-server==2.4.1"


def alarm_mcp_path(trader_id: str) -> str:
    """Where keelx serves a Trader's own Alarm MCP endpoint."""
    return f"/traders/{trader_id}/mcp"


def alpaca_mcp_server(credentials: AlpacaCredentials) -> dict[str, Any]:
    """The Alpaca MCP server on a paper account, with its full toolset, run by
    `uvx` as the session's child process with one Trader's keys."""
    return {
        "type": "stdio",
        "command": "uvx",
        "args": [ALPACA_MCP_PACKAGE],
        "env": {
            "ALPACA_API_KEY": credentials.api_key,
            "ALPACA_SECRET_KEY": credentials.secret_key,
            "ALPACA_PAPER_TRADE": "true",
        },
    }


class SessionRunner:
    def __init__(
        self,
        *,
        store: Store,
        harness: Harness,
        clock: Clock,
        broker: Broker,
        secrets: SecretStore,
        traders: TraderService,
        transcripts: TranscriptFiles,
        dreams: DreamSessions,
        telemetry: Telemetry,
        server_url: str,
        max_concurrent_sessions: int,
        full_access: bool = False,
    ) -> None:
        self._store = store
        self._harness = harness
        self._clock = clock
        self._broker = broker
        self._secrets = secrets
        self._traders = traders
        self._transcripts = transcripts
        self._dreams = dreams
        self._telemetry = telemetry
        self._server_url = server_url.rstrip("/")
        self._max_concurrent_sessions = max_concurrent_sessions
        self._full_access = full_access  # Wakes only: a Dream never gets it.
        # Slots taken by sessions this runner started, guarded by the claim lock.
        # Counted here rather than from stored sessions, so a session whose end
        # could not be recorded still frees its slot.
        self._slots_taken = 0
        self._claim_lock = threading.Lock()
        self._work = threading.Event()
        self._stopping = threading.Event()
        self._loop: threading.Thread | None = None

    def notify(self) -> None:
        """New work may be pending: wake the dispatch loop."""
        self._work.set()

    def run_until_idle(self) -> None:
        """Run every startable session on this thread until none is left."""
        while claimed := self._claim():
            for session in claimed:
                self._run(session)

    def recover(self) -> None:
        """Record sessions left running by a server that stopped as failed, so
        their Traders can wake again. Wake batches are dropped; a Dream's wiki
        is restored."""
        for session in self._store.sessions.fail_all_running(
            "The server stopped while this session was running", self._clock.now()
        ):
            logger.warning(
                "Session %s of Trader %s was cut off by a server stop",
                session.id,
                session.trader_id,
            )
            if session.kind == "dream":
                self._dreams.restore(session)

    def start(self) -> None:
        """Recover from the last stop, then start the background dispatch loop."""
        self.recover()
        self._stopping.clear()
        self._loop = threading.Thread(target=self._dispatch_loop, name="keelx-runner", daemon=True)
        self._loop.start()
        self.notify()

    def stop(self) -> None:
        """Stop dispatching. Running sessions are not waited for: a session cut
        off by the server stopping is recorded as failed at the next start."""
        self._stopping.set()
        self.notify()
        if self._loop is not None:
            self._loop.join()
            self._loop = None

    def _dispatch_loop(self) -> None:
        while True:
            self._work.wait()
            self._work.clear()
            if self._stopping.is_set():
                return
            try:
                claimed = self._claim()
            except Exception:
                logger.exception("Could not start pending sessions")
                continue
            for session in claimed:
                threading.Thread(
                    target=self._run,
                    args=(session,),
                    name=f"keelx-session-{session[0].id}",
                    daemon=True,
                ).start()

    def _claim(self) -> list[Claimed]:
        """Start a session for each unpaused Trader with pending work and no
        running session, while slots are free, the Trader waiting longest
        first: its queued Dream, or a Wake that takes all of its pending items."""
        claimed: list[Claimed] = []
        with self._claim_lock:
            for trader_id in self._store.sessions.traders_with_pending():
                if self._slots_taken >= self._max_concurrent_sessions:
                    break
                if self._store.sessions.running_for(trader_id) is not None:
                    continue
                started = self._start_dream(trader_id) or self._start_wake(trader_id)
                if started is None:  # Paused since it was listed.
                    continue
                self._slots_taken += 1
                claimed.append(started)
        return claimed

    def _start_dream(self, trader_id: str) -> Claimed | None:
        """Start the Trader's queued Dream, unless its pending Nudges or
        Firings have waited longer."""
        dream = self._store.dreams.queued(trader_id)
        if dream is None:
            return None
        oldest = self._store.sessions.oldest_pending_at(trader_id)
        if oldest is not None and oldest < dream.started_at:
            return None
        started = self._store.dreams.start(dream.id, self._clock.now())
        return (started, None) if started is not None else None

    def _start_wake(self, trader_id: str) -> Claimed | None:
        session = Session(
            id=uuid.uuid4().hex,
            trader_id=trader_id,
            kind="wake",
            status="running",
            started_at=self._clock.now(),
        )
        batch = self._store.sessions.start_wake(session)
        if batch is None:
            return None
        session = replace(
            session,
            nudge_ids=tuple(n.id for n in batch.nudges),
            firing_ids=tuple(f.id for f in batch.firings),
        )
        return session, batch

    def _run(self, claimed: Claimed) -> None:
        session, batch = claimed
        try:
            with self._telemetry.session(session, batch) as observe:
                if session.kind == "dream":
                    finished = self._run_dream(session)
                else:
                    assert batch is not None, "a Wake has its batch"
                    finished = self._run_wake(session, batch)
                observe(finished)
        finally:
            with self._claim_lock:
                self._slots_taken -= 1
            self.notify()

    def _run_wake(self, session: Session, batch: WakeBatch) -> Session:
        finished = self._run_harness(session, lambda: self._request(session, batch))
        with self._recording_end(session):
            self._store.sessions.finish(finished)
        if finished.outcome != "succeeded":
            logger.warning(
                "Session %s of Trader %s %s; its batch of %d Nudge(s) and %d Firing(s) "
                "is dropped: %s",
                session.id,
                session.trader_id,
                finished.outcome,
                len(batch.nudges),
                len(batch.firings),
                finished.error,
            )
        return finished

    def _run_dream(self, session: Session) -> Session:
        try:
            prepared = self._dreams.prepare(session)
        except Exception as exc:
            logger.exception(
                "Could not prepare Dream %s of Trader %s", session.id, session.trader_id
            )
            failed = self._with_totals(
                self._ended(replace(session, outcome="failed", error=_error(exc))),
                Transcript(input=""),
            )
            with self._recording_end(session):
                self._store.dreams.finish(failed, salient_offset=None)
            return failed
        folder = self._traders.folder_of(session.trader_id)
        transcripts = self._transcripts.sessions_folder(session.trader_id)
        finished = self._run_harness(
            session,
            lambda: HarnessRequest(
                session_id=session.id,
                trader_id=session.trader_id,
                working_dir=folder,
                input_message=prepared.input_message,
                timeout=load_trader_config(folder).session_timeout,
                # It reads the transcripts, and neither trades nor sets Alarms.
                readable_dirs=(transcripts,),
            ),
        )
        with self._recording_end(session):
            self._dreams.conclude(prepared, finished)
        if finished.outcome != "succeeded":
            logger.warning(
                "Dream %s of Trader %s %s; its wiki is restored: %s",
                session.id,
                session.trader_id,
                finished.outcome,
                finished.error,
            )
        return finished

    def _run_harness(self, session: Session, request: Callable[[], HarnessRequest]) -> Session:
        """Run the session and return it finished, with its totals, whatever happens."""
        try:
            result = self._harness.run(request())
        except Exception as exc:  # A broken adapter must not leave the Trader stuck.
            logger.exception("Session %s of Trader %s crashed", session.id, session.trader_id)
            finished = self._ended(replace(session, outcome="failed", error=_error(exc)))
            transcript = Transcript(input="")
        else:
            self._save_transcripts(session, result)
            transcript = result.transcript
            finished = self._ended(
                replace(
                    session,
                    outcome=result.outcome,
                    final_reply=transcript.final_reply,
                    error=result.error,
                )
            )
        return self._with_totals(finished, transcript)

    def _with_totals(self, finished: Session, transcript: Transcript) -> Session:
        return replace(finished, totals=SessionTotals.of(transcript, trades=self._trades(finished)))

    def _trades(self, session: Session) -> int | None:
        """How many orders were created in the Trader's account while the
        session ran; None if the Broker cannot tell."""
        assert session.ended_at is not None, "a finished session has its end"
        try:
            credentials = self._secrets.load_alpaca(session.trader_id)
            if credentials is None:
                return None
            return len(self._broker.orders(credentials, session.started_at, session.ended_at))
        except Exception:  # A Broker outage must not lose the session's outcome.
            logger.warning(
                "Could not count the trades of session %s of Trader %s",
                session.id,
                session.trader_id,
                exc_info=True,
            )
            return None

    def _ended(self, session: Session) -> Session:
        return replace(session, status="finished", ended_at=self._clock.now())

    @contextmanager
    def _recording_end(self, session: Session) -> Iterator[None]:
        try:
            yield
        except Exception:
            # The session stays recorded as running, and its Trader stays
            # blocked, until the next start recovers it.
            logger.exception("Could not record the end of session %s", session.id)
            raise

    def _request(self, session: Session, batch: WakeBatch) -> HarnessRequest:
        folder = self._traders.folder_of(session.trader_id)
        credentials = self._secrets.load_alpaca(session.trader_id)
        return HarnessRequest(
            session_id=session.id,
            trader_id=session.trader_id,
            working_dir=folder,
            input_message=build_wake_input(
                folder,
                batch,
                session.started_at,
                brokerage=self._brokerage(session, credentials),
                active_alarms=self._store.alarms.list_active(session.trader_id),
            ),
            timeout=load_trader_config(folder).session_timeout,
            mcp_servers=self._mcp_servers(session, credentials),
            full_access=self._full_access,
        )

    def _mcp_servers(
        self, session: Session, credentials: AlpacaCredentials | None
    ) -> dict[str, dict[str, Any]]:
        # Only its own Trader's endpoint and keys: a session never sees another
        # Trader's Alarms or account.
        servers: dict[str, dict[str, Any]] = {
            KEELX_MCP_SERVER: {
                "type": "http",
                "url": self._server_url + alarm_mcp_path(session.trader_id),
            }
        }
        if credentials is not None:
            servers[ALPACA_MCP_SERVER] = alpaca_mcp_server(credentials)
        return servers

    def _brokerage(
        self, session: Session, credentials: AlpacaCredentials | None
    ) -> Brokerage | BrokerageUnavailable:
        if credentials is None:
            return BrokerageUnavailable("no Alpaca keys are stored for you")
        try:
            return Brokerage(self._broker.account(credentials), self._broker.positions(credentials))
        except Exception as exc:  # A Broker outage must not stop the Wake.
            logger.warning(
                "Could not read the account of Trader %s for session %s",
                session.trader_id,
                session.id,
                exc_info=True,
            )
            return BrokerageUnavailable(f"the broker could not be reached ({type(exc).__name__})")

    def _save_transcripts(self, session: Session, result: HarnessResult) -> None:
        try:
            self._transcripts.save(
                session.trader_id, session.id, result.raw_output, result.transcript
            )
        except Exception:  # Losing a transcript must not lose the session's outcome.
            logger.exception("Could not save the transcripts of session %s", session.id)


def _error(exc: Exception) -> str:
    return f"{type(exc).__name__}: {exc}"
