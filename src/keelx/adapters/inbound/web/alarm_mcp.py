"""Each Trader's Alarm MCP endpoint: Streamable HTTP, at /traders/<trader_id>/mcp.

One MCP server serves every Trader. Each tool takes its Trader from the URL of
the request, so a session given only its own Trader's endpoint can only see
and change that Trader's Alarms. The tools call the same AlarmService as the
HTTP API. v1 has no token: isolation relies on each session being given only
its own endpoint, and on keelx listening on localhost. The endpoint also
refuses requests whose Host is neither a loopback address nor the bind address
(DNS rebinding).
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.streamable_http_manager import StreamableHTTPASGIApp, StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import Field
from starlette.routing import Route
from starlette.types import Receive, Scope, Send

from keelx.core import Core
from keelx.domain.alarm import Alarm, AlarmNotFound, InvalidAlarm
from keelx.domain.trader import InvalidTraderId, TraderNotFound
from keelx.services.session_runner import alarm_mcp_path

_LOOPBACK_HOSTS = ["127.0.0.1", "127.0.0.1:*", "localhost", "localhost:*", "[::1]", "[::1]:*"]

_DOMAIN_ERRORS = (AlarmNotFound, InvalidAlarm, InvalidTraderId, TraderNotFound)

INSTRUCTIONS = (
    "Your Alarms wake you up in a new session. A time Alarm fires once, at its exact "
    "fire time; an Alarm with an expiry that passes before it fires is dropped. Give "
    "times in ISO 8601 with a timezone offset."
)


def build_alarm_mcp(core: Core) -> StreamableHTTPSessionManager:
    """The MCP server's session manager, to run for the app's lifetime."""
    server = MCPServer("keelx", instructions=INSTRUCTIONS)
    bind_host = core.settings.server_url.removeprefix("http://").rsplit(":", 1)[0]

    @server.tool()
    def set_time_alarm(
        fire_at: Annotated[
            datetime,
            Field(description="When to wake you, ISO 8601 with offset, e.g. 2026-01-05T09:25:00-05:00"),
        ],
        ctx: Context,
        expires_at: Annotated[
            datetime | None,
            Field(description="Optional: if the Alarm has not fired by then, drop it"),
        ] = None,
        note: Annotated[
            str | None, Field(description="Optional: why you set it, shown to you when it fires")
        ] = None,
    ) -> dict[str, Any]:
        """Set a one-shot Alarm that wakes you at an exact date and time."""
        with _as_tool_errors():
            alarm = core.alarms.set_time_alarm(
                _trader_of(ctx), fire_at, expires_at=expires_at, note=note
            )
        return _view(alarm)

    @server.tool()
    def list_alarms(ctx: Context) -> list[dict[str, Any]]:
        """List your active Alarms, soonest first."""
        with _as_tool_errors():
            return [_view(a) for a in core.alarms.list_alarms(_trader_of(ctx))]

    @server.tool()
    def cancel_alarm(
        alarm_id: Annotated[str, Field(description="The id of one of your active Alarms")],
        ctx: Context,
    ) -> str:
        """Cancel one of your active Alarms."""
        with _as_tool_errors():
            core.alarms.cancel_alarm(_trader_of(ctx), alarm_id)
        return f"Alarm {alarm_id} cancelled."

    # Builds the session manager. Stateless with JSON responses: each call
    # stands alone, and nothing is pushed to the client between calls.
    server.streamable_http_app(
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=sorted({*_LOOPBACK_HOSTS, bind_host, f"{bind_host}:*"}),
            allowed_origins=[],
        ),
    )
    return server.session_manager


def alarm_mcp_route(manager_of: Callable[[], StreamableHTTPSessionManager]) -> Route:
    """The route of every Trader's endpoint, served by the session manager the
    app builds when it starts."""

    return Route(
        alarm_mcp_path("{trader_id}"), _LateASGIApp(manager_of), methods=["GET", "POST", "DELETE"]
    )


class _LateASGIApp:
    """An ASGI app (not a request handler, which a plain function would be)
    serving through a session manager that exists only once the app has started."""

    def __init__(self, manager_of: Callable[[], StreamableHTTPSessionManager]) -> None:
        self._manager_of = manager_of

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await StreamableHTTPASGIApp(self._manager_of())(scope, receive, send)


def _trader_of(ctx: Context) -> str:
    request = ctx.request_context.request
    trader_id = getattr(request, "path_params", {}).get("trader_id")
    if not isinstance(trader_id, str):
        raise ToolError("This endpoint is not addressed to a Trader")
    return trader_id


@contextmanager
def _as_tool_errors() -> Iterator[None]:
    """Domain errors reach the Trader as tool errors it can read and act on."""
    try:
        yield
    except _DOMAIN_ERRORS as exc:
        raise ToolError(str(exc)) from exc


def _view(alarm: Alarm) -> dict[str, Any]:
    return {
        "id": alarm.id,
        "kind": alarm.kind,
        "fire_at": alarm.fire_at.isoformat(),
        "expires_at": alarm.expires_at.isoformat() if alarm.expires_at else None,
        "note": alarm.note,
    }
