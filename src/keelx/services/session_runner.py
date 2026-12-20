"""The session runner: turns each Trader's pending Nudges and Firings into Wake sessions.

A Trader runs one session at a time, and at most `max_concurrent_sessions`
run at once across all Traders: a Trader beyond the limit waits for a free
slot. A paused Trader starts no session; what arrives for it is held. Nudges
and Firings that arrive while a Trader is in a session stay pending and are
delivered together in its next Wake, once the session ends. A session that crashes or times out drops its batch: the failure
is recorded on the Session and logged, and nothing is retried.

In the server, `start()` runs a dispatch loop on a background thread and each
session on its own thread. Tests call `run_until_idle()` instead, which runs
sessions one after another on the calling thread.
"""

from __future__ import annotations

import logging
import threading
import uuid
from dataclasses import replace
from typing import Any

from keelx.domain.harness import HarnessRequest, HarnessResult
from keelx.domain.ports import Broker, Clock, Harness, SecretStore, Store
from keelx.domain.trader import AlpacaCredentials
from keelx.domain.wake import Session, WakeBatch

from .trader_config import load_trader_config
from .traders import TraderService
from .transcripts import TranscriptFiles
from .wake_input import Brokerage, BrokerageUnavailable, build_wake_input

logger = logging.getLogger("keelx.sessions")

Wake = tuple[Session, WakeBatch]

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
        server_url: str,
        max_concurrent_sessions: int,
    ) -> None:
        self._store = store
        self._harness = harness
        self._clock = clock
        self._broker = broker
        self._secrets = secrets
        self._traders = traders
        self._transcripts = transcripts
        self._server_url = server_url.rstrip("/")
        self._max_concurrent_sessions = max_concurrent_sessions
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
        """Run every startable Wake on this thread until none is left."""
        while wakes := self._claim_wakes():
            for wake in wakes:
                self._run(wake)

    def recover(self) -> None:
        """Record sessions left running by a server that stopped as failed, so
        their Traders can wake again. Their batches are dropped."""
        for session in self._store.sessions.fail_all_running(
            "The server stopped while this session was running", self._clock.now()
        ):
            logger.warning(
                "Session %s of Trader %s was cut off by a server stop; its batch is dropped",
                session.id, session.trader_id,
            )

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
                wakes = self._claim_wakes()
            except Exception:
                logger.exception("Could not start pending Wakes")
                continue
            for wake in wakes:
                threading.Thread(
                    target=self._run, args=(wake,), name=f"keelx-session-{wake[0].id}", daemon=True
                ).start()

    def _claim_wakes(self) -> list[Wake]:
        """Start a Wake session for each unpaused Trader with pending Nudges or
        Firings and no running session, while slots are free, the Trader
        waiting longest first. Each takes all of its Trader's pending items."""
        wakes: list[Wake] = []
        with self._claim_lock:
            for trader_id in self._store.sessions.traders_with_pending():
                if self._slots_taken >= self._max_concurrent_sessions:
                    break
                if self._store.sessions.running_for(trader_id) is not None:
                    continue
                session = Session(
                    id=uuid.uuid4().hex,
                    trader_id=trader_id,
                    kind="wake",
                    status="running",
                    started_at=self._clock.now(),
                )
                batch = self._store.sessions.start_wake(session)
                if batch is None:  # Paused since it was listed.
                    continue
                self._slots_taken += 1
                session = replace(
                    session,
                    nudge_ids=tuple(n.id for n in batch.nudges),
                    firing_ids=tuple(f.id for f in batch.firings),
                )
                wakes.append((session, batch))
        return wakes

    def _run(self, wake: Wake) -> None:
        try:
            self._run_session(wake)
        finally:
            with self._claim_lock:
                self._slots_taken -= 1
            self.notify()

    def _run_session(self, wake: Wake) -> None:
        session, batch = wake
        try:
            result = self._harness.run(self._request(session, batch))
        except Exception as exc:  # A broken adapter must not leave the Trader stuck.
            logger.exception("Session %s of Trader %s crashed", session.id, session.trader_id)
            finished = replace(session, outcome="failed", error=f"{type(exc).__name__}: {exc}")
        else:
            self._save_transcripts(session, result)
            finished = replace(
                session,
                outcome=result.outcome,
                final_reply=result.transcript.final_reply,
                error=result.error,
            )
        finished = replace(finished, status="finished", ended_at=self._clock.now())
        try:
            self._store.sessions.finish(finished)
        except Exception:
            # The session stays recorded as running, and its Trader stays
            # blocked, until the next start recovers it.
            logger.exception("Could not record the end of session %s", session.id)
            raise
        if finished.outcome != "succeeded":
            logger.warning(
                "Session %s of Trader %s %s; its batch of %d Nudge(s) and %d Firing(s) "
                "is dropped: %s",
                session.id, session.trader_id, finished.outcome,
                len(batch.nudges), len(batch.firings), finished.error,
            )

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
            return Brokerage(
                self._broker.account(credentials), self._broker.positions(credentials)
            )
        except Exception as exc:  # A Broker outage must not stop the Wake.
            logger.warning(
                "Could not read the account of Trader %s for session %s",
                session.trader_id, session.id, exc_info=True,
            )
            return BrokerageUnavailable(f"the broker could not be reached ({type(exc).__name__})")

    def _save_transcripts(self, session: Session, result: HarnessResult) -> None:
        try:
            self._transcripts.save(
                session.trader_id, session.id, result.raw_output, result.transcript
            )
        except Exception:  # Losing a transcript must not lose the session's outcome.
            logger.exception("Could not save the transcripts of session %s", session.id)

