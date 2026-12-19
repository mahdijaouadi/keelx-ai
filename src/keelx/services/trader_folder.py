"""Builds a Trader's folder from the template shipped with keelx."""

from __future__ import annotations

import shutil
from importlib.resources import files
from importlib.resources.abc import Traversable
from pathlib import Path

TEMPLATE = files("keelx.config") / "templates" / "trader"


def build_trader_folder(folder: Path, template: Traversable = TEMPLATE) -> None:
    """Create `folder` from the template, all at once or not at all.

    The template is copied into a staging folder next to the target and then
    renamed into place, so a failure never leaves a half-built Trader folder.
    """
    staging = folder.with_name(f".{folder.name}.building")
    if staging.exists():
        shutil.rmtree(staging)
    try:
        _copy_tree(template, staging)
        staging.rename(folder)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def _copy_tree(source: Traversable, target: Path) -> None:
    target.mkdir(parents=True)
    for entry in source.iterdir():
        if entry.is_dir():
            _copy_tree(entry, target / entry.name)
        else:
            (target / entry.name).write_bytes(entry.read_bytes())
