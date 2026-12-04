"""Repair deletion records left for objects that were created again."""

import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from altero.settings import get_settings


def test_upgrade_drops_stale_records_and_versions_only_returned_objects(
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
        command.upgrade(config, "9f3a72c8d641")
        with sqlite3.connect(path) as db:
            for library_id in (1, 2):
                db.execute(
                    "INSERT INTO libraries (id, type, owner_id, name, version, public) "
                    "VALUES (?, 'USER', ?, '', ?, 0)",
                    (library_id, library_id, library_id * 10),
                )
            dates = "'2026-01-01', '2026-01-01', '2026-01-01'"
            for item_id, key in ((1, "BACK2345"), (2, "KEPT2345")):
                db.execute(
                    "INSERT INTO items (id, library_id, key, version, item_type, deleted, "
                    "in_publications, sort_title, sort_creator, sort_date, date_added, "
                    f"date_modified, server_date_modified) VALUES "
                    f"(?, 1, ?, 5, 'book', 0, 0, '', '', '', {dates})",
                    (item_id, key),
                )
            db.execute(
                "INSERT INTO collections (id, library_id, key, version, name, deleted, "
                f"date_added, date_modified, server_date_modified) VALUES "
                f"(1, 1, 'CBAC2345', 4, 'Returned', 0, {dates})"
            )
            db.execute(
                "INSERT INTO searches (id, library_id, key, version, name, deleted, "
                f"date_added, date_modified, server_date_modified) VALUES "
                f"(1, 2, 'SBAC2345', 3, 'Returned', 0, {dates})"
            )
            db.executemany(
                "INSERT INTO deleted_objects (library_id, object_type, key, version) "
                "VALUES (?, ?, ?, 2)",
                [
                    (1, "item", "BACK2345"),
                    (1, "collection", "CBAC2345"),
                    (1, "item", "GXNE2345"),  # Still gone: the record stays.
                    (1, "collection", "KEPT2345"),  # An item's key, not a collection's.
                    (1, "tag", "BACK2345"),  # Not an object this repair covers.
                    (2, "search", "SBAC2345"),
                    (2, "item", "SBAC2345"),
                ],
            )
        command.upgrade(config, "head")
    finally:
        get_settings.cache_clear()

    with sqlite3.connect(path) as db:
        assert sorted(db.execute("SELECT library_id, object_type, key FROM deleted_objects")) == [
            (1, "collection", "KEPT2345"),
            (1, "item", "GXNE2345"),
            (1, "tag", "BACK2345"),
            (2, "item", "SBAC2345"),
        ]
        # One new version per library, taken by the objects that came back.
        assert dict(db.execute("SELECT id, version FROM libraries")) == {1: 11, 2: 21}
        assert dict(db.execute("SELECT key, version FROM items")) == {
            "BACK2345": 11,
            "KEPT2345": 5,
        }
        assert dict(db.execute("SELECT key, version FROM collections")) == {"CBAC2345": 11}
        assert dict(db.execute("SELECT key, version FROM searches")) == {"SBAC2345": 21}
