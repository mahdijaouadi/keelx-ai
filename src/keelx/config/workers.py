"""keelx must run in exactly one worker process.

Alarms, the Scheduler and the session runner live in the server process, so a
second worker would fire every Alarm twice. uvicorn starts its workers with
the parent's command line (multiprocessing's spawn method) and environment,
so each worker can read the worker count it was started with.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping, Sequence


class MultipleWorkersError(RuntimeError):
    pass


def ensure_single_worker(
    argv: Sequence[str] | None = None, environ: Mapping[str, str] | None = None
) -> None:
    argv = sys.argv if argv is None else argv
    environ = os.environ if environ is None else environ

    workers = _workers_from_argv(argv)
    if workers is None:
        workers = _to_int(environ.get("WEB_CONCURRENCY"))
    if workers is not None and workers > 1:
        raise MultipleWorkersError(
            f"keelx must run as a single worker process, but {workers} workers were "
            "configured. A second worker would fire every Alarm twice. Start keelx "
            "without --workers and without WEB_CONCURRENCY."
        )


def _workers_from_argv(argv: Sequence[str]) -> int | None:
    found: int | None = None
    args = list(argv[1:])
    for i, arg in enumerate(args):
        following = args[i + 1] if i + 1 < len(args) else None
        if arg in ("--workers", "-w"):
            found = _to_int(following)
        elif arg.startswith("--workers="):
            found = _to_int(arg.split("=", 1)[1])
        elif arg.startswith("-w") and arg[2:].isdigit():
            found = _to_int(arg[2:])
    return found


def _to_int(raw: str | None) -> int | None:
    try:
        return int(raw) if raw is not None else None
    except ValueError:
        return None
