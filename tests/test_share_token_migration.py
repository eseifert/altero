"""Links shared before share tokens were stored as digests keep working."""

import hashlib
import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from altero.settings import get_settings


def test_upgrade_stores_the_digest_of_every_existing_token(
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
    tokens = ("a" * 43, "b" * 43)
    try:
        command.upgrade(config, "4613be15ef20")
        with sqlite3.connect(path) as db:
            for index, token in enumerate(tokens):
                db.execute(
                    "INSERT INTO collection_shares (id, token, library_id, collection_id, "
                    "created_by_user_id, created) VALUES (?, ?, 1, 1, 1, '2026-01-01')",
                    (index + 1, token),
                )
        command.upgrade(config, "head")
        with sqlite3.connect(path) as db:
            stored = [
                row[0] for row in db.execute("SELECT token FROM collection_shares ORDER BY id")
            ]
        assert stored == [hashlib.sha256(token.encode()).hexdigest() for token in tokens]
    finally:
        get_settings.cache_clear()
