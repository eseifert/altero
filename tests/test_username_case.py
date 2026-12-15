"""A username names one account whatever its case, as sign-in reads it."""

import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession

from altero.errors import InvalidInputError
from altero.models import User
from altero.services import admin, profiles, webauth
from altero.settings import get_settings

PASSWORD = "correct horse battery staple"


async def test_a_name_differing_only_in_case_is_refused(session: AsyncSession) -> None:
    """``alice`` after ``Alice`` could never sign in by name: both fold alike."""
    await admin.create_user(session, username="Alice")

    with pytest.raises(InvalidInputError):
        await admin.create_user(session, username="alice")


async def test_case_is_folded_beyond_ascii(session: AsyncSession) -> None:
    """SQLite's own lower() leaves Ä alone; the stored key does not."""
    await admin.create_user(session, username="Ädam")

    with pytest.raises(InvalidInputError):
        await admin.create_user(session, username="ädam")


async def test_registration_refuses_it_too(session: AsyncSession) -> None:
    await webauth.register(session, username="Alice", password=PASSWORD, email="a@example.org")

    with pytest.raises(InvalidInputError):
        await webauth.register(
            session,
            username="ALICE",
            password=PASSWORD,
            email="b@example.org",
            allow_registration=True,
        )


async def test_sign_in_finds_the_account_in_any_case(session: AsyncSession) -> None:
    await webauth.register(session, username="Ädam", password=PASSWORD, email="a@example.org")

    result = await webauth.login(session, username="ÄDAM", password=PASSWORD)

    assert result.session.user_id == 1


async def test_a_grandfathered_pair_resolves_by_exact_spelling_first(
    session: AsyncSession,
) -> None:
    """Two accounts an older version let in stay reachable, each by its own name."""
    first = await admin.create_user(session, username="Alice")
    await session.execute(
        insert(User).values(
            id=2, username="alice", username_key=None, display_name="", administrator=False
        )
    )
    await session.commit()

    async def found(typed: str) -> int | None:
        user = await admin.find_by_username(session, typed)
        return user.id if user else None

    assert await found("alice") == 2
    assert await found("Alice") == first.id
    assert await found("ALICE") == first.id
    assert (await profiles.find_by_username(session, "alice")).id == 2
    assert (await profiles.find_by_username(session, "ALICE")).id == first.id


def test_upgrade_keeps_existing_case_duplicates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The oldest holds the name; the others keep their accounts and spelling."""
    path = tmp_path / "upgraded.sqlite"
    monkeypatch.setenv("ALTERO_DATABASE_URL", f"sqlite+aiosqlite:///{path}")
    get_settings.cache_clear()
    config = Config()
    config.set_main_option(
        "script_location", str(Path(__file__).resolve().parents[1] / "migrations")
    )
    try:
        command.upgrade(config, "0fc6e8f72c98")
        with sqlite3.connect(path) as db:
            db.executemany(
                "INSERT INTO users (id, username, display_name, administrator) "
                "VALUES (?, ?, '', 0)",
                [(1, "bob"), (2, "Alice"), (3, "ALICE"), (4, "alice"), (5, "Ädam")],
            )
        command.upgrade(config, "head")
    finally:
        get_settings.cache_clear()

    with sqlite3.connect(path) as db:
        assert dict(db.execute("SELECT id, username_key FROM users")) == {
            1: "bob",
            2: "alice",
            3: None,
            4: None,
            5: "ädam",
        }
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "INSERT INTO users (id, username, username_key, display_name, administrator) "
                "VALUES (6, 'aLICE', 'alice', '', 0)"
            )
