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
    ("argv", "environ"),
    [
        (["uvicorn", "keelx.adapters.web.app:app"], {}),
        (["uvicorn", "keelx.adapters.web.app:app", "--workers", "1"], {}),
        (["uvicorn", "keelx.adapters.web.app:app", "--workers=1"], {"WEB_CONCURRENCY": "1"}),
    ],
)
def test_a_single_worker_is_accepted(argv: list[str], environ: dict[str, str]) -> None:
    ensure_single_worker(argv, environ)


@pytest.mark.parametrize(
    ("argv", "environ"),
    [
        (["uvicorn", "keelx.adapters.web.app:app", "--workers", "2"], {}),
        (["uvicorn", "keelx.adapters.web.app:app", "--workers=4"], {}),
        (["uvicorn", "keelx.adapters.web.app:app"], {"WEB_CONCURRENCY": "3"}),
        (["gunicorn", "-w", "2", "keelx.adapters.web.app:app"], {}),
    ],
)
def test_more_than_one_worker_is_refused(argv: list[str], environ: dict[str, str]) -> None:
    with pytest.raises(MultipleWorkersError, match="single worker"):
        ensure_single_worker(argv, environ)
