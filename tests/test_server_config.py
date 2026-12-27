from __future__ import annotations

from pathlib import Path

import pytest

from keelx.config.settings import Settings
from keelx.config.workers import MultipleWorkersError, ensure_single_worker


def test_settings_defaults() -> None:
    settings = Settings.from_env({"KEELX_DATA_DIR": "/srv/keelx"})

    assert settings.data_dir == Path("/srv/keelx")
    assert settings.resolved_database_url == "sqlite:///" + Path("/srv/keelx/keelx.db").as_posix()
    assert settings.telemetry_endpoint is None
    assert settings.max_concurrent_sessions == 2
    assert settings.bind_address == "127.0.0.1"
    assert settings.full_access is False


def test_settings_come_from_environment_variables() -> None:
    settings = Settings.from_env(
        {
            "KEELX_DATA_DIR": "data",
            "KEELX_DATABASE_URL": "sqlite:///other.db",
            "KEELX_TELEMETRY_ENDPOINT": "http://localhost:4317",
            "KEELX_MAX_CONCURRENT_SESSIONS": "5",
            "KEELX_BIND_ADDRESS": "0.0.0.0",
        }
    )

    assert settings.data_dir == Path("data")
    assert settings.resolved_database_url == "sqlite:///other.db"
    assert settings.telemetry_endpoint == "http://localhost:4317"
    assert settings.max_concurrent_sessions == 5
    assert settings.bind_address == "0.0.0.0"


@pytest.mark.parametrize("raw", ["0", "two"])
def test_an_invalid_concurrency_limit_is_refused(raw: str) -> None:
    with pytest.raises(ValueError, match="KEELX_MAX_CONCURRENT_SESSIONS"):
        Settings.from_env({"KEELX_MAX_CONCURRENT_SESSIONS": raw})


@pytest.mark.parametrize(
    ("raw", "expected"), [("1", True), ("true", True), ("0", False), ("False", False), ("", False)]
)
def test_full_access_is_switched_on_and_off(raw: str, expected: bool) -> None:
    assert Settings.from_env({"KEELX_FULL_ACCESS": raw}).full_access is expected


def test_an_unclear_full_access_value_is_refused() -> None:
    with pytest.raises(ValueError, match="KEELX_FULL_ACCESS"):
        Settings.from_env({"KEELX_FULL_ACCESS": "yes please"})


@pytest.mark.parametrize(
    ("argv", "environ"),
    [
        (["uvicorn", "keelx.app:app"], {}),
        (["uvicorn", "keelx.app:app", "--workers", "1"], {}),
        (["uvicorn", "keelx.app:app", "--workers=1"], {"WEB_CONCURRENCY": "1"}),
    ],
)
def test_a_single_worker_is_accepted(argv: list[str], environ: dict[str, str]) -> None:
    ensure_single_worker(argv, environ)


@pytest.mark.parametrize(
    ("argv", "environ"),
    [
        (["uvicorn", "keelx.app:app", "--workers", "2"], {}),
        (["uvicorn", "keelx.app:app", "--workers=4"], {}),
        (["uvicorn", "keelx.app:app"], {"WEB_CONCURRENCY": "3"}),
        (["gunicorn", "-w", "2", "keelx.app:app"], {}),
    ],
)
def test_more_than_one_worker_is_refused(argv: list[str], environ: dict[str, str]) -> None:
    with pytest.raises(MultipleWorkersError, match="single worker"):
        ensure_single_worker(argv, environ)


@pytest.mark.parametrize(
    ("bind_address", "url"),
    [
        ("127.0.0.1", "http://127.0.0.1:8000"),
        ("0.0.0.0", "http://127.0.0.1:8000"),
        ("::", "http://[::1]:8000"),
        ("192.168.1.5", "http://192.168.1.5:8000"),
    ],
)
def test_sessions_reach_keelx_through_its_bind_address(bind_address: str, url: str) -> None:
    assert Settings(data_dir=Path("d"), bind_address=bind_address).server_url == url
