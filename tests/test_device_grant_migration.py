"""Clients registered before the device grant became opt-in keep it."""

import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from altero.settings import get_settings


def test_upgrade_lets_every_existing_client_keep_the_device_grant(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "upgraded.sqlite"
    monkeypatch.setenv("ALTERO_DATABASE_URL", f"sqlite+aiosqlite:///{path}")
    get_settings.cache_clear()
    config = Config()
    config.set_main_option(
        "script_location", str(Path(__file__).resolve().parents[1] / "migrations")
    )
    try:
        command.upgrade(config, "7e2c3d84b07f")
        with sqlite3.connect(path) as db:
            for index, secret in enumerate((None, "argon2-hash")):
                db.execute(
                    "INSERT INTO oauth_clients (id, client_id, name, secret_hash, redirect_uris, "
                    "post_logout_redirect_uris, scopes, description) "
                    "VALUES (?, ?, '', ?, 'https://app.example/cb', '', 'openid', '')",
                    (index + 1, f"client{index}", secret),
                )
        command.upgrade(config, "head")
        with sqlite3.connect(path) as db:
            assert dict(db.execute("SELECT client_id, device_grant FROM oauth_clients")) == {
                "client0": 1,
                "client1": 1,
            }
            db.execute(
                "INSERT INTO oauth_clients (id, client_id, name, redirect_uris, "
                "post_logout_redirect_uris, scopes, description) "
                "VALUES (3, 'later', '', 'https://app.example/cb', '', 'openid', '')"
            )
            assert db.execute(
                "SELECT device_grant FROM oauth_clients WHERE client_id = 'later'"
            ).fetchone() == (0,)
    finally:
        get_settings.cache_clear()
