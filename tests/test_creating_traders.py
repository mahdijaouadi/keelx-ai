from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from keelx.config.settings import Settings
from keelx.domain.trader import (
    AlpacaCredentials,
    InvalidTraderId,
    TraderAlreadyExists,
    TraderNotFound,
)

from .conftest import World


def test_creating_a_trader_builds_its_folder_from_the_template(world: World) -> None:
    trader = world.core.traders.create_trader(
        "swing", AlpacaCredentials("PKTESTKEY", "sekret")
    )

    folder = world.settings.data_dir / "traders" / "swing"
    assert world.core.traders.folder_of(trader.id) == folder
    for relative in [
        "trader.toml",
        "persona.md",
        "notes.md",
        "salient.md",
        "dream.md",
        "wiki/index.md",
    ]:
        assert (folder / relative).is_file(), relative


def test_a_created_trader_is_stored_and_survives_a_restart(world: World) -> None:
    created = world.core.traders.create_trader(
        "swing", AlpacaCredentials("PKTESTKEY", "sekret")
    )

    core = world.restart()

    assert core.traders.get_trader("swing") == created
    assert created.created_at == world.clock.now()


def test_listing_and_viewing_traders(world: World) -> None:
    traders = world.core.traders
    traders.create_trader("swing", AlpacaCredentials("K1", "S1"))
    traders.create_trader("intraday", AlpacaCredentials("K2", "S2"))

    assert [t.id for t in traders.list_traders()] == ["intraday", "swing"]
    assert traders.folder_of("intraday") == world.settings.traders_dir / "intraday"


def test_viewing_an_unknown_trader_fails(world: World) -> None:
    with pytest.raises(TraderNotFound):
        world.core.traders.get_trader("nobody")


def test_alpaca_keys_are_stored_outside_the_trader_folder(world: World) -> None:
    trader = world.core.traders.create_trader(
        "swing", AlpacaCredentials("PKTESTKEY", "sekret-value")
    )

    for path in world.core.traders.folder_of(trader.id).rglob("*"):
        if path.is_file():
            text = path.read_text(encoding="utf-8")
            assert "PKTESTKEY" not in text and "sekret-value" not in text, path
    assert world.core.secrets.load_alpaca("swing") == AlpacaCredentials(
        "PKTESTKEY", "sekret-value"
    )
    assert world.settings.secrets_dir.resolve() not in world.core.traders.folder_of(trader.id).resolve().parents


def test_traders_returned_by_the_core_never_carry_credentials(world: World) -> None:
    traders = world.core.traders
    created = traders.create_trader(
        "swing", AlpacaCredentials("PKTESTKEY", "sekret-value")
    )

    for trader in [created, traders.get_trader("swing"), *traders.list_traders()]:
        dumped = repr(trader) + repr(vars(trader))
        assert "PKTESTKEY" not in dumped and "sekret-value" not in dumped


def test_creating_a_trader_twice_fails_and_keeps_the_first(world: World) -> None:
    traders = world.core.traders
    traders.create_trader("swing", AlpacaCredentials("K1", "S1"))
    (world.settings.traders_dir / "swing" / "notes.md").write_text("my notes")

    with pytest.raises(TraderAlreadyExists):
        traders.create_trader("swing", AlpacaCredentials("K2", "S2"))

    assert (world.settings.traders_dir / "swing" / "notes.md").read_text() == "my notes"
    assert world.core.secrets.load_alpaca("swing") == AlpacaCredentials("K1", "S1")


@pytest.mark.parametrize(
    "bad_id", ["", "Swing", "../escape", "a/b", "a\\b", "con", "with space", "-x", "x" * 64]
)
def test_trader_ids_must_be_safe_folder_names_on_every_os(world: World, bad_id: str) -> None:
    with pytest.raises(InvalidTraderId):
        world.core.traders.create_trader(bad_id, AlpacaCredentials("K", "S"))

    assert world.core.traders.list_traders() == []
    assert list(world.settings.traders_dir.iterdir()) == []


def test_the_default_persona_sets_the_memory_rules(world: World) -> None:
    trader = world.core.traders.create_trader(
        "swing", AlpacaCredentials("K", "S")
    )

    persona = (world.core.traders.folder_of(trader.id) / "persona.md").read_text(encoding="utf-8")
    assert "Keep it current" in persona  # notes.md
    assert "append it" in persona and "salient.md" in persona
    assert "Treat it as read-only" in persona  # wiki/


def test_moving_the_data_folder_keeps_traders_working(world: World, tmp_path: Path) -> None:
    world.core.traders.create_trader("swing", AlpacaCredentials("K", "S"))

    moved = tmp_path / "moved-data"
    shutil.move(world.settings.data_dir, moved)
    world.settings = Settings(data_dir=moved)
    core = world.restart()

    assert core.traders.folder_of("swing") == moved / "traders" / "swing"
    assert (core.traders.folder_of("swing") / "persona.md").is_file()
    assert core.secrets.load_alpaca("swing") == AlpacaCredentials("K", "S")
