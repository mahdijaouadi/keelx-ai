"""Reads what the salient log gained since a Dream offset.

The offset counts bytes: the log is append-only, so everything after it is new.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger("keelx.dreams")

SALIENT = "salient.md"


@dataclass(frozen=True)
class NewSalient:
    text: str
    # The offset to store once these entries are in the wiki.
    end: int

    @property
    def has_entries(self) -> bool:
        return bool(self.text.strip())


def salient_size(folder: Path) -> int:
    path = folder / SALIENT
    return path.stat().st_size if path.is_file() else 0


def read_new_salient(folder: Path, offset: int) -> NewSalient:
    path = folder / SALIENT
    data = path.read_bytes() if path.is_file() else b""
    if offset > len(data):
        # The log was cut short by hand: read it all again rather than nothing.
        logger.warning("%s is shorter than its Dream offset %d: reading it all", path, offset)
        offset = 0
    return NewSalient(data[offset:].decode("utf-8", errors="replace"), len(data))
