"""The ASGI entry point: `uvicorn keelx.app:app`."""

from keelx.adapters.inbound.web.app import app

__all__ = ["app"]
