"""Fill the date ``sort=date`` orders by for items stored before it."""

import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from altero.settings import get_settings


def test_upgrade_reads_every_stored_date(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "upgraded.sqlite"
    monkeypatch.setenv("ALTERO_DATABASE_URL", f"sqlite+aiosqlite:///{path}")
    get_settings.cache_clear()
    config = Config()
    config.set_main_option(
        "script_location", str(Path(__file__).resolve().parents[1] / "migrations")
    )
    try:
        command.upgrade(config, "9d6d05e2566f")
        with sqlite3.connect(path) as db:
            db.execute(
                "INSERT INTO libraries (id, type, owner_id, name, version, public) "
                "VALUES (1, 'USER', 1, '', 1, 0)"
            )
            dates = "'2026-01-01', '2026-01-01', '2026-01-01'"
            for item_id, sort_date in enumerate(["May 2, 2014", "", "foo", "2014"], start=1):
                db.execute(
                    "INSERT INTO items (id, library_id, key, version, item_type, deleted, "
                    "in_publications, sort_title, sort_creator, sort_date, date_added, "
                    f"date_modified, server_date_modified) VALUES "
                    f"(?, 1, ?, 1, 'book', 0, 0, '', '', ?, {dates})",
                    (item_id, f"ITEM{item_id}234", sort_date),
                )
        command.upgrade(config, "head")
    finally:
        get_settings.cache_clear()

    with sqlite3.connect(path) as db:
        assert dict(db.execute("SELECT id, sort_date_sql FROM items")) == {
            1: "2014-05-02",
            2: "",
            3: "0000-00-00",
            4: "2014-00-00",
        }
