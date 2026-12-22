"""The engine's own settings: what every SQLite connection is opened with."""

import asyncio
import os
import sqlite3
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event

import anyio
import pytest
from sqlalchemy import QueuePool, event, make_url, text
from sqlalchemy.ext.asyncio import create_async_engine

from altero.db import Database
from altero.models import LibraryType
from altero.services.auth import get_library
from altero.settings import Settings
from tests.factories import make_item, make_user


async def _item_statistics(database: Database) -> int | None:
    """Return how many items SQLite's planner believes there are, if it has a figure."""
    async with database.engine.connect() as connection:
        exists = await connection.scalar(
            text("SELECT count(*) FROM sqlite_master WHERE name = 'sqlite_stat1'")
        )
        if not exists:
            return None
        row = await connection.scalar(
            text("SELECT stat FROM sqlite_stat1 WHERE idx = 'ix_items_library_version'")
        )
    return int(row.split()[0]) if row else None


async def _add_items(database: Database, count: int) -> None:
    async with database.session_factory() as session:
        library = await get_library(session, LibraryType.USER, 1)
        for _ in range(count):
            await make_item(session, library)


class TestPlannerStatistics:
    """SQLite plans without statistics until somebody runs ANALYZE, and nobody did.

    A library of 30k items then took 25 s for a tag listing that takes a fraction
    of a second once the planner knows how many rows each index holds.
    """

    async def test_a_connection_gives_an_unanalysed_database_statistics(
        self, tmp_path: Path
    ) -> None:
        settings = Settings(database_url=f"sqlite+aiosqlite:///{tmp_path / 'stats.sqlite'}")
        first = Database(settings)
        await first.create_all()
        async with first.session_factory() as session:
            await make_user(session, user_id=1)
        await _add_items(first, 20)
        await first.dispose()

        second = Database(settings)
        try:
            assert await _item_statistics(second) == 20
        finally:
            await second.dispose()

    async def test_optimizing_catches_up_with_a_library_that_grew(self, tmp_path: Path) -> None:
        settings = Settings(database_url=f"sqlite+aiosqlite:///{tmp_path / 'grown.sqlite'}")
        database = Database(settings)
        try:
            await database.create_all()
            async with database.session_factory() as session:
                await make_user(session, user_id=1)
            await _add_items(database, 5)
            await database.optimize()
            assert await _item_statistics(database) == 5

            await _add_items(database, 200)
            await database.optimize()

            assert await _item_statistics(database) == 205
        finally:
            await database.dispose()


class TestConnectionSettings:
    async def test_a_connection_does_not_wait_for_somebody_elses_write(
        self, tmp_path: Path
    ) -> None:
        """Opening one refreshes the statistics, which is a write of its own,
        so a read that needed a new connection waited five seconds."""
        path = tmp_path / "busy.sqlite"
        database = Database(Settings(database_url=f"sqlite+aiosqlite:///{path}"))
        await database.create_all()
        async with database.session_factory() as session:
            await make_user(session, user_id=1)
        await _add_items(database, 20)
        await database.dispose()

        writer = sqlite3.connect(path, isolation_level=None)
        writer.execute("BEGIN IMMEDIATE")
        try:
            started = time.monotonic()
            async with database.engine.connect() as connection:
                count = await connection.scalar(text("SELECT count(*) FROM items"))
                timeout = await connection.scalar(text("PRAGMA busy_timeout"))
            waited = time.monotonic() - started
        finally:
            writer.close()
            await database.dispose()

        assert count == 20
        assert waited < 2
        # What the connection is then used for still waits its turn.
        assert timeout == 5000

    async def test_a_sqlite_connection_reads_through_a_memory_mapping(self, tmp_path: Path) -> None:
        """Shared through the OS page cache, so no memory per connection."""
        database = Database(Settings(database_url=f"sqlite+aiosqlite:///{tmp_path / 'db.sqlite'}"))
        async with database.engine.connect() as connection:
            mmap = await connection.scalar(text("PRAGMA mmap_size"))
        await database.dispose()

        assert mmap == 268435456

    def test_the_pool_takes_its_size_from_the_settings(self, tmp_path: Path) -> None:
        database = Database(
            Settings(
                database_url=f"sqlite+aiosqlite:///{tmp_path / 'db.sqlite'}",
                database_pool_size=3,
                database_max_overflow=4,
            )
        )
        pool = database.engine.sync_engine.pool

        assert isinstance(pool, QueuePool)
        assert (pool.size(), pool._max_overflow) == (3, 4)

    def test_a_postgresql_pool_is_sized_the_same_way(self) -> None:
        database = Database(
            Settings(
                database_url="postgresql+asyncpg://altero:altero@localhost:1/altero",
                database_pool_size=8,
            )
        )

        pool = database.engine.sync_engine.pool

        assert isinstance(pool, QueuePool)
        assert pool.size() == 8

    def test_an_in_memory_database_keeps_its_single_connection(self) -> None:
        Database(Settings(database_url="sqlite+aiosqlite:///:memory:"))


async def test_cancelling_a_read_returns_the_connection_slot(tmp_path: Path) -> None:
    """A disconnected SSE reader must leave the pool usable by the next request.

    Starlette cancels streaming responses with an AnyIO cancel scope, which
    delivers cancellation again at every await. Hold a real SQLite statement
    in its worker until that cancellation arrives, including during cleanup.
    """
    database = Database(
        Settings(
            database_url=f"sqlite+aiosqlite:///{tmp_path / 'cancel.sqlite'}",
            database_pool_size=1,
            database_max_overflow=0,
        )
    )
    entered = Event()
    released = Event()

    def held_read() -> int:
        entered.set()
        assert released.wait(10), "The test did not release the SQLite worker"
        return 1

    @event.listens_for(database.engine.sync_engine, "connect")
    def install_barrier(connection, _record) -> None:
        connection.create_function("held_read", 0, held_read)

    async def read() -> None:
        async with database.session_factory() as session:
            await session.execute(text("SELECT held_read()"))

    try:
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(read)
            assert await asyncio.to_thread(entered.wait, 10)
            tasks.cancel_scope.cancel()
            released.set()

        pool = database.engine.sync_engine.pool
        assert isinstance(pool, QueuePool)
        assert pool.checkedout() == 0
        async with database.session_factory() as session:
            assert await session.scalar(text("SELECT 42")) == 42
    finally:
        released.set()
        await database.dispose()


POSTGRES_URL = os.environ.get("ALTERO_TEST_POSTGRES_URL")


@pytest.mark.skipif(not POSTGRES_URL, reason="ALTERO_TEST_POSTGRES_URL is not set")
async def test_postgresql_sessions_run_in_utc() -> None:
    """Columns filled by ``now()`` are compared with UTC in Python, so a server
    whose default zone is the host's must not shift them."""
    assert POSTGRES_URL
    name = make_url(POSTGRES_URL).database
    owner = create_async_engine(POSTGRES_URL)
    async with owner.connect() as connection:
        await connection.execute(
            text(f"ALTER DATABASE \"{name}\" SET timezone TO 'America/New_York'")
        )
        await connection.commit()
    database = Database(Settings(database_url=POSTGRES_URL))
    try:
        async with database.engine.connect() as connection:
            zone = (await connection.execute(text("SHOW TIME ZONE"))).scalar_one()
            stamp = (await connection.execute(text("SELECT now()::timestamp"))).scalar_one()
        assert zone == "UTC"
        assert abs(stamp - datetime.now(UTC).replace(tzinfo=None)) < timedelta(minutes=1)
    finally:
        await database.dispose()
        async with owner.connect() as connection:
            await connection.execute(text(f'ALTER DATABASE "{name}" RESET timezone'))
            await connection.commit()
        await owner.dispose()
