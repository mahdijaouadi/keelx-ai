"""Each session's transcript, kept twice under the data folder's logs/:

    logs/<trader_id>/sessions/<session_id>/raw.log          the harness's own output
    logs/<trader_id>/sessions/<session_id>/transcript.json  the keelx transcript

Dreams and session totals read the normalized copy; the raw one is for debugging.
"""

from __future__ import annotations

import json
from pathlib import Path

from keelx.domain.trader import validate_trader_id
from keelx.domain.transcript import Transcript

RAW = "raw.log"
NORMALIZED = "transcript.json"


class TranscriptFiles:
    def __init__(self, logs_dir: Path) -> None:
        self._logs_dir = logs_dir

    def sessions_folder(self, trader_id: str) -> Path:
        """Where all of a Trader's session transcripts are kept."""
        return self._logs_dir / validate_trader_id(trader_id) / "sessions"

    def folder_of(self, trader_id: str, session_id: str) -> Path:
        return self.sessions_folder(trader_id) / session_id

    def normalized_path(self, trader_id: str, session_id: str) -> Path:
        return self.folder_of(trader_id, session_id) / NORMALIZED

    def save(self, trader_id: str, session_id: str, raw: str, transcript: Transcript) -> None:
        folder = self.folder_of(trader_id, session_id)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / RAW).write_text(raw, encoding="utf-8")
        (folder / NORMALIZED).write_text(
            json.dumps(transcript.to_json(), indent=2, ensure_ascii=False), encoding="utf-8"
        )

    def load(self, trader_id: str, session_id: str) -> Transcript:
        path = self.normalized_path(trader_id, session_id)
        return Transcript.from_json(json.loads(path.read_text(encoding="utf-8")))
