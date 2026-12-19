"""`python -m keelx`: run the server in one worker, bound per KEELX_BIND_ADDRESS/KEELX_PORT."""

from __future__ import annotations

import uvicorn

from keelx.config.settings import Settings


def main() -> None:
    settings = Settings.from_env()
    uvicorn.run(
        "keelx.adapters.web.app:app",
        host=settings.bind_address,
        port=settings.port,
        workers=1,
    )


if __name__ == "__main__":
    main()
