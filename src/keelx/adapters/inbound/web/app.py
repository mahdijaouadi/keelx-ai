"""The inbound web adapter: FastAPI app, launched manually with uvicorn.

    uvicorn keelx.app:app

Background work (Scheduler, Watcher, weekly Dreams, session runner) and each Trader's Alarm
MCP endpoint are tied to the lifespan.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import datetime
from decimal import Decimal
from typing import Annotated

from fastapi import Depends, FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from pydantic import BaseModel, SecretStr

from keelx.adapters.inbound.web.alarm_mcp import alarm_mcp_route, build_alarm_mcp
from keelx.adapters.inbound.web.request_guard import RequestGuard
from keelx.adapters.outbound.alpaca_broker import AlpacaBroker
from keelx.adapters.outbound.alpaca_market_data import AlpacaMarketData
from keelx.adapters.outbound.claude_code_harness import ClaudeCodeHarness
from keelx.adapters.outbound.no_telemetry import NoTelemetry
from keelx.adapters.outbound.otel_telemetry import OtelTelemetry
from keelx.adapters.outbound.system_clock import SystemClock
from keelx.config.settings import Settings
from keelx.config.workers import ensure_single_worker
from keelx.core import Core, build_core
from keelx.domain.alarm import Alarm, AlarmNotFound, InvalidAlarm
from keelx.domain.trader import (
    AlpacaCredentials,
    InvalidTraderId,
    Trader,
    TraderAlreadyExists,
    TraderNotFound,
)
from keelx.domain.wake import NudgeMessageEmpty, Session, SessionNotFound

logger = logging.getLogger("keelx")


def build_production_core() -> Core:
    settings = Settings.from_env()
    endpoint = settings.telemetry_endpoint
    return build_core(
        settings,
        clock=SystemClock(),
        harness=ClaudeCodeHarness(telemetry_endpoint=endpoint),
        broker=AlpacaBroker(),
        market_data=AlpacaMarketData(),
        telemetry=OtelTelemetry.to_endpoint(endpoint) if endpoint else NoTelemetry(),
    )


def get_core(request: Request) -> Core:
    core: Core = request.app.state.core
    return core


CoreDep = Annotated[Core, Depends(get_core)]


class CreateTraderRequest(BaseModel):
    id: str
    alpaca_api_key: SecretStr
    alpaca_secret_key: SecretStr


class TraderView(BaseModel):
    """What the API shows of a Trader. Credentials are write-only."""

    id: str
    created_at: datetime
    folder: str
    paused: bool

    @classmethod
    def of(cls, trader: Trader, core: Core) -> TraderView:
        folder = str(core.traders.folder_of(trader.id))
        return cls(id=trader.id, created_at=trader.created_at, folder=folder, paused=trader.paused)


class NudgeRequest(BaseModel):
    message: str


class NudgeAccepted(BaseModel):
    id: str


class DreamAccepted(BaseModel):
    """The queued Dream's session ID: follow it at `/sessions/{id}`."""

    id: str


class SessionTotalsView(BaseModel):
    """What a finished session used and did. `trades` is null if the Broker
    could not tell."""

    duration_seconds: float
    input_tokens: int
    output_tokens: int
    cache_write_tokens: int
    cache_read_tokens: int
    turns: int
    tool_calls: int
    skills: list[str]
    trades: int | None

    @classmethod
    def of(cls, session: Session) -> SessionTotalsView | None:
        totals, duration = session.totals, session.duration
        if totals is None or duration is None:
            return None
        return cls(
            duration_seconds=duration.total_seconds(),
            input_tokens=totals.input_tokens,
            output_tokens=totals.output_tokens,
            cache_write_tokens=totals.cache_write_tokens,
            cache_read_tokens=totals.cache_read_tokens,
            turns=totals.turns,
            tool_calls=totals.tool_calls,
            skills=list(totals.skills),
            trades=totals.trades,
        )


class SessionView(BaseModel):
    id: str
    trader_id: str
    kind: str
    status: str
    outcome: str | None
    final_reply: str | None
    error: str | None
    started_at: datetime
    ended_at: datetime | None
    nudge_ids: list[str]
    firing_ids: list[str]
    # Null until the session finishes, and for one cut off by a server stop.
    totals: SessionTotalsView | None

    @classmethod
    def of(cls, session: Session) -> SessionView:
        return cls(
            id=session.id,
            trader_id=session.trader_id,
            kind=session.kind,
            status=session.status,
            outcome=session.outcome,
            final_reply=session.final_reply,
            error=session.error,
            started_at=session.started_at,
            ended_at=session.ended_at,
            nudge_ids=list(session.nudge_ids),
            firing_ids=list(session.firing_ids),
            totals=SessionTotalsView.of(session),
        )


class AlarmView(BaseModel):
    id: str
    trader_id: str
    kind: str
    status: str
    note: str | None
    created_at: datetime
    # Time Alarms only.
    fire_at: datetime | None
    # Price Alarms only.
    symbol: str | None
    level: Decimal | None
    direction: str | None
    checkpoint: datetime | None

    @classmethod
    def of(cls, alarm: Alarm) -> AlarmView:
        price = alarm.price
        return cls(
            id=alarm.id,
            trader_id=alarm.trader_id,
            kind=alarm.kind,
            status=alarm.status,
            note=alarm.note,
            created_at=alarm.created_at,
            fire_at=alarm.fire_at,
            symbol=price.symbol if price else None,
            level=price.level if price else None,
            direction=price.direction if price else None,
            checkpoint=alarm.checkpoint,
        )


_ERROR_STATUS: dict[type[Exception], int] = {
    InvalidTraderId: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidAlarm: status.HTTP_422_UNPROCESSABLE_CONTENT,
    AlarmNotFound: status.HTTP_404_NOT_FOUND,
    NudgeMessageEmpty: status.HTTP_422_UNPROCESSABLE_CONTENT,
    TraderAlreadyExists: status.HTTP_409_CONFLICT,
    TraderNotFound: status.HTTP_404_NOT_FOUND,
    SessionNotFound: status.HTTP_404_NOT_FOUND,
}


def create_app(core_factory: Callable[[], Core] = build_production_core) -> FastAPI:
    def alarm_mcp_manager() -> StreamableHTTPSessionManager:
        manager: StreamableHTTPSessionManager = app.state.alarm_mcp
        return manager

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        ensure_single_worker()
        core = core_factory()
        app.state.core = core
        app.state.alarm_mcp = alarm_mcp = build_alarm_mcp(core)
        # Everything missed while stopped fires before the runner starts, so
        # each Trader gets it all in one Wake.
        await asyncio.to_thread(core.catch_up)
        core.runner.start()
        try:
            core.scheduler.start()
            try:
                core.watcher.start()
                try:
                    core.dreams.start()
                    try:
                        async with alarm_mcp.run():
                            logger.info("keelx started with data folder %s", core.settings.data_dir)
                            yield
                    finally:
                        core.dreams.stop()
                finally:
                    core.watcher.stop()
            finally:
                core.scheduler.stop()
        finally:
            core.runner.stop()
            core.telemetry.shutdown()  # Sends what is still buffered.

    app = FastAPI(title="keelx", lifespan=lifespan)
    app.add_middleware(RequestGuard)
    app.router.routes.append(alarm_mcp_route(alarm_mcp_manager))

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Pydantic echoes the offending input, which may hold credentials: drop it.
        errors = [
            {k: v for k, v in error.items() if k in ("loc", "msg", "type")}
            for error in exc.errors()
        ]
        return JSONResponse(status_code=422, content={"detail": errors})

    async def domain_error(_: Request, exc: Exception) -> JSONResponse:
        return JSONResponse(status_code=_ERROR_STATUS[type(exc)], content={"detail": str(exc)})

    for error_type in _ERROR_STATUS:
        app.add_exception_handler(error_type, domain_error)

    @app.post("/traders", status_code=status.HTTP_201_CREATED)
    def create_trader(body: CreateTraderRequest, core: CoreDep) -> TraderView:
        alpaca = AlpacaCredentials(
            body.alpaca_api_key.get_secret_value(), body.alpaca_secret_key.get_secret_value()
        )
        return TraderView.of(core.traders.create_trader(body.id, alpaca), core)

    @app.get("/traders")
    def list_traders(core: CoreDep) -> list[TraderView]:
        return [TraderView.of(t, core) for t in core.traders.list_traders()]

    @app.get("/traders/{trader_id}")
    def get_trader(trader_id: str, core: CoreDep) -> TraderView:
        return TraderView.of(core.traders.get_trader(trader_id), core)

    @app.post("/traders/{trader_id}/pause")
    def pause_trader(trader_id: str, core: CoreDep) -> TraderView:
        """Start no more sessions; Nudges and Firings are held until resumed."""
        return TraderView.of(core.pauses.pause(trader_id), core)

    @app.post("/traders/{trader_id}/resume")
    def resume_trader(trader_id: str, core: CoreDep) -> TraderView:
        """Wake again: everything held is delivered in one Wake."""
        return TraderView.of(core.pauses.resume(trader_id), core)

    @app.post("/traders/{trader_id}/nudges", status_code=status.HTTP_202_ACCEPTED)
    def nudge_trader(trader_id: str, body: NudgeRequest, core: CoreDep) -> NudgeAccepted:
        return NudgeAccepted(id=core.nudges.nudge(trader_id, body.message).id)

    @app.post("/traders/{trader_id}/dreams", status_code=status.HTTP_202_ACCEPTED)
    def queue_dream(trader_id: str, core: CoreDep) -> DreamAccepted:
        """Queue a Dream now; it waits for the Trader's session slot. A Dream
        already queued is returned instead of a second one."""
        return DreamAccepted(id=core.dreams.request(trader_id).id)

    @app.get("/traders/{trader_id}/sessions")
    def list_sessions(trader_id: str, core: CoreDep) -> list[SessionView]:
        return [SessionView.of(s) for s in core.sessions.list_for_trader(trader_id)]

    @app.get("/traders/{trader_id}/alarms")
    def list_alarms(trader_id: str, core: CoreDep) -> list[AlarmView]:
        """The Trader's active Alarms, soonest first."""
        return [AlarmView.of(a) for a in core.alarms.list_alarms(trader_id)]

    @app.delete("/traders/{trader_id}/alarms/{alarm_id}", status_code=status.HTTP_204_NO_CONTENT)
    def cancel_alarm(trader_id: str, alarm_id: str, core: CoreDep) -> None:
        core.alarms.cancel_alarm(trader_id, alarm_id)

    @app.get("/sessions/{session_id}")
    def get_session(session_id: str, core: CoreDep) -> SessionView:
        return SessionView.of(core.sessions.get(session_id))

    return app


app = create_app()
