"""Recording when and where an API key was last used.

This exists to answer one question in the key list: which of these can I
revoke? A key with no recorded use, or one last seen a year ago from an address
nobody recognises, is a key to remove.

It is deliberately not an audit log. A syncing client makes a great many
requests and writing on each would put a write in front of every read, so a key
is touched at most once per interval -- and immediately when the address
changes, because that is the part somebody would want to see straight away.
"""

import asyncio
from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

import httpx2
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from altero.models import ApiKey
from altero.services import admin, keyusage


class TestTheService:
    async def test_a_burst_writes_once(
        self, app: Any, session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The requests arriving while the first write is under way must not
        each decide that it is time to write as well."""
        await admin.create_user(session, username="ada")
        key = await admin.create_api_key(session, username="ada", name="laptop")
        writes: list[object] = []
        execute = AsyncSession.execute

        async def counted(self: AsyncSession, statement: Any, *args: Any, **kwargs: Any) -> Any:
            writes.append(statement)
            await asyncio.sleep(0)
            return await execute(self, statement, *args, **kwargs)

        monkeypatch.setattr(AsyncSession, "execute", counted)
        factory = app.state.database.session_factory
        async with factory() as first, factory() as second:
            await asyncio.gather(
                keyusage.record(first, key.id, address="192.0.2.10", user_agent=None),
                keyusage.record(second, key.id, address="192.0.2.10", user_agent=None),
            )

        assert len(writes) == 1

    async def test_it_records_the_time_address_and_client(self, session: AsyncSession) -> None:
        await admin.create_user(session, username="ada")
        key = await admin.create_api_key(session, username="ada", name="laptop")

        await keyusage.record(session, key.id, address="192.0.2.10", user_agent="Zotero/7.0")

        await session.refresh(key)
        assert key.last_used is not None
        assert key.last_address == "192.0.2.10"
        assert key.last_user_agent == "Zotero/7.0"

    async def test_a_second_use_within_the_interval_is_not_written(
        self, session: AsyncSession
    ) -> None:
        """Otherwise every request in a sync is also a write."""
        await admin.create_user(session, username="ada")
        key = await admin.create_api_key(session, username="ada", name="laptop")
        await keyusage.record(session, key.id, address="192.0.2.10", user_agent="Zotero")
        await session.refresh(key)
        first = key.last_used

        await keyusage.record(session, key.id, address="192.0.2.10", user_agent="Zotero")

        await session.refresh(key)
        assert key.last_used == first

    async def test_a_different_address_is_written_at_once(self, session: AsyncSession) -> None:
        """The interesting case is exactly the one worth not delaying."""
        await admin.create_user(session, username="ada")
        key = await admin.create_api_key(session, username="ada", name="laptop")
        await keyusage.record(session, key.id, address="192.0.2.10", user_agent="Zotero")

        await keyusage.record(session, key.id, address="198.51.100.7", user_agent="Zotero")

        await session.refresh(key)
        assert key.last_address == "198.51.100.7"

    async def test_two_addresses_in_turn_are_written_once_each(
        self, session: AsyncSession, app: Any
    ) -> None:
        """A dual-stack host or a laptop on two networks alternates between them."""

        await admin.create_user(session, username="ada")
        key = await admin.create_api_key(session, username="ada", name="laptop")

        with capture_sql_including_bookkeeping(app) as statements:
            for moment in range(6):
                address = ("192.0.2.10", "2001:db8::1")[moment % 2]
                await keyusage.record(
                    session, key.id, address=address, user_agent="Zotero", now=float(moment)
                )

        assert len([s for s in statements if s.startswith("UPDATE api_keys")]) == 2

    async def test_the_interval_can_pass(self, session: AsyncSession) -> None:
        await admin.create_user(session, username="ada")
        key = await admin.create_api_key(session, username="ada", name="laptop")
        await keyusage.record(session, key.id, address="192.0.2.10", user_agent="Zotero", now=0.0)
        await session.refresh(key)
        first = key.last_used

        await keyusage.record(
            session,
            key.id,
            address="192.0.2.10",
            user_agent="Zotero",
            now=keyusage.INTERVAL_SECONDS + 1,
        )

        await session.refresh(key)
        assert key.last_used != first

    async def test_an_overlong_user_agent_is_cut_rather_than_refused(
        self, session: AsyncSession
    ) -> None:
        """A header is whatever the caller sent; it must not break a request."""
        await admin.create_user(session, username="ada")
        key = await admin.create_api_key(session, username="ada", name="laptop")

        await keyusage.record(session, key.id, address="192.0.2.10", user_agent="z" * 900)

        await session.refresh(key)
        assert key.last_user_agent is not None
        assert len(key.last_user_agent) <= 255

    async def test_an_unknown_address_is_recorded_as_nothing(self, session: AsyncSession) -> None:
        await admin.create_user(session, username="ada")
        key = await admin.create_api_key(session, username="ada", name="laptop")

        await keyusage.record(session, key.id, address=None, user_agent="Zotero")

        await session.refresh(key)
        assert key.last_used is not None
        assert key.last_address is None

    async def test_a_key_that_has_gone_is_not_an_error(self, session: AsyncSession) -> None:
        """Revoked mid-request is a race, not a failure to report."""
        await keyusage.record(session, 9999, address="192.0.2.10", user_agent="Zotero")


class TestThroughTheApi:
    async def test_using_a_key_records_it(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await admin.create_user(session, username="ada")
        key = await admin.create_api_key(session, username="ada", name="laptop")

        await client.get(
            "/users/1/items",
            headers={"Zotero-API-Key": key.key, "User-Agent": "Zotero/7.0.9"},
        )

        stored = await session.get(ApiKey, key.id)
        assert stored is not None
        await session.refresh(stored)
        assert stored.last_used is not None
        assert stored.last_user_agent == "Zotero/7.0.9"

    async def test_an_unauthenticated_request_records_nothing(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await admin.create_user(session, username="ada")
        key = await admin.create_api_key(session, username="ada", name="laptop")

        await client.get("/users/1/items")

        stored = await session.get(ApiKey, key.id)
        assert stored is not None
        assert stored.last_used is None

    async def test_a_rejected_key_records_nothing(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await admin.create_user(session, username="ada")
        key = await admin.create_api_key(session, username="ada", name="laptop")

        await client.get("/users/1/items", headers={"Zotero-API-Key": "not a real key"})

        stored = await session.get(ApiKey, key.id)
        assert stored is not None
        assert stored.last_used is None

    async def test_a_web_session_does_not_touch_any_key(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """The cookie path is not a key, and must not look like one being used."""
        from tests.test_web_routes import register

        await register(client)
        key = await admin.create_api_key(session, username="ada", name="laptop")

        await client.get("/web/libraries")

        stored = await session.get(ApiKey, key.id)
        assert stored is not None
        assert stored.last_used is None


@contextmanager
def capture_sql_including_bookkeeping(app: Any) -> Generator[list[str]]:
    """Every statement, the key-usage write that ``capture_sql`` leaves out included."""
    from sqlalchemy import event

    statements: list[str] = []
    engine = app.state.database.engine.sync_engine

    def record(_connection: Any, _cursor: Any, statement: str, *_rest: Any) -> None:
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", record)
