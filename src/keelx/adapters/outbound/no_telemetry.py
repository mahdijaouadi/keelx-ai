"""The Telemetry port when no telemetry endpoint is configured: records nothing."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager

from keelx.domain.wake import Session, WakeBatch


class NoTelemetry:
    @contextmanager
    def session(
        self, session: Session, batch: WakeBatch | None
    ) -> Iterator[Callable[[Session], None]]:
        yield lambda finished: None

    def shutdown(self) -> None:
        pass
