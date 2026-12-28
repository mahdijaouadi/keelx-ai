"""Refuses requests that a web page open in the operator's browser could forge.

keelx has no authentication and listens on localhost, which the operator's
browser can reach too. A foreign `Origin` means that another site's page sent
the request; a foreign `Host` means that the page's own domain name was pointed
at this machine (DNS rebinding). This is not authentication: any program that
can reach keelx's port can still use the API.
"""

from __future__ import annotations

import logging
import re
from ipaddress import ip_address

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from keelx.config.settings import Settings

logger = logging.getLogger("keelx.requests")

LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "[::1]")

_WILDCARD_ADDRESSES = ("0.0.0.0", "::")
# A name or IPv4 address, or an IPv6 address in brackets, then an optional port.
_HOST = re.compile(r"([a-z0-9._-]+|\[[0-9a-f:.]+\])(?::[0-9]+)?")


def bind_host(settings: Settings) -> str:
    """The bind address as a Host header names it, without the port; the
    loopback address if keelx listens on every address."""
    return settings.server_url.removeprefix("http://").rsplit(":", 1)[0].lower()


class RequestGuard:
    """ASGI middleware in front of every route. It reads the settings from the
    app's core, which exists only once the app has started."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            refusal = _refusal(Headers(scope=scope), scope["app"].state.core.settings)
            if refusal is not None:
                await refusal(scope, receive, send)
                return
        await self._app(scope, receive, send)


def _refusal(headers: Headers, settings: Settings) -> JSONResponse | None:
    hosts = [host.lower() for host in headers.getlist("host")]
    if len(hosts) != 1 or not _is_own_host(hosts[0], settings):
        logger.warning("Refused a request with Host %.200r", hosts)
        return JSONResponse(status_code=421, content={"detail": "Host not allowed"})
    # Browsers name the page's origin; curl and sessions send none.
    origins = [origin.lower() for origin in headers.getlist("origin")]
    if origins and origins not in ([f"http://{hosts[0]}"], [f"https://{hosts[0]}"]):
        logger.warning("Refused a request with Origin %.200r", origins)
        return JSONResponse(status_code=403, content={"detail": "Origin not allowed"})
    return None


def _is_own_host(host: str, settings: Settings) -> bool:
    match = _HOST.fullmatch(host)
    if match is None:
        return False
    name = match[1]
    if name in LOOPBACK_HOSTS or name == bind_host(settings):
        return True
    # Listening on every address, keelx cannot tell which are its own. Any IP
    # address will do: DNS rebinding needs a domain name.
    return settings.bind_address in _WILDCARD_ADDRESSES and _is_ip_address(name)


def _is_ip_address(name: str) -> bool:
    try:
        ip_address(name.strip("[]"))
    except ValueError:
        return False
    return True
