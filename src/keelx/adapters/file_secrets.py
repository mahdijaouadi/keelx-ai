"""SecretStore adapter: one JSON file per Trader under the data folder's secrets/."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

from keelx.domain.trader import AlpacaCredentials


class FileSecretStore:
    def __init__(self, secrets_dir: Path) -> None:
        self._dir = secrets_dir

    def _alpaca_file(self, trader_id: str) -> Path:
        return self._dir / trader_id / "alpaca.json"

    def save_alpaca(self, trader_id: str, credentials: AlpacaCredentials) -> None:
        path = self._alpaca_file(trader_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"api_key": credentials.api_key, "secret_key": credentials.secret_key}
        # Create the file readable by its owner only (ignored on Windows).
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f)

    def load_alpaca(self, trader_id: str) -> AlpacaCredentials | None:
        path = self._alpaca_file(trader_id)
        if not path.is_file():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        return AlpacaCredentials(api_key=data["api_key"], secret_key=data["secret_key"])

    def delete_alpaca(self, trader_id: str) -> None:
        shutil.rmtree(self._dir / trader_id, ignore_errors=True)
