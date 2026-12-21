"""A migration cut short on SQLite can be run again."""

import sqlite3
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from alembic.ddl.impl import DefaultImpl

from altero.settings import get_settings


def schema(path: Path) -> dict[str, list[Any]]:
    """Everything the database holds, but for the order a table lists its constraints in."""
    with sqlite3.connect(path) as db:
        return {
            name: sorted(line.strip(" ,\t") for line in sql.splitlines())
            for name, sql in db.execute("SELECT name, sql FROM sqlite_master WHERE sql IS NOT NULL")
        }


@pytest.mark.parametrize("stop_after", [3, 60, 200])
def test_it_goes_on_where_it_stopped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stop_after: int
) -> None:
    """Each statement was committed alone, so the next start met half a migration
    -- ``duplicate column name`` -- and every start after it as well."""
    config = Config()
    config.set_main_option(
        "script_location", str(Path(__file__).resolve().parents[1] / "migrations")
    )

    def upgrade(name: str) -> Path:
        path = tmp_path / name
        monkeypatch.setenv("ALTERO_DATABASE_URL", f"sqlite+aiosqlite:///{path}")
        get_settings.cache_clear()
        try:
            command.upgrade(config, "head")
        finally:
            get_settings.cache_clear()
        return path

    whole = upgrade("whole.sqlite")

    execute = DefaultImpl._exec
    statements = 0

    def cut_short(self: DefaultImpl, *args: Any, **options: Any) -> Any:
        nonlocal statements
        statements += 1
        if statements > stop_after:
            raise KeyboardInterrupt
        return execute(self, *args, **options)

    with monkeypatch.context() as patch:
        patch.setattr(DefaultImpl, "_exec", cut_short)
        with pytest.raises(KeyboardInterrupt):
            upgrade("stopped.sqlite")

    assert schema(upgrade("stopped.sqlite")) == schema(whole)
