"""A request never waits for a second pooled connection while holding one.

Recording when a key was used takes a session of its own. Done while the
request's session still held its connection, every request in a burst after a
quiet minute held one connection and waited for another, and once the pool was
spent that way nothing finished until the pool timed out. A pool of a single
connection makes one request enough to show it.
"""

import asyncio
from pathlib import Path

import httpx2
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from altero.settings import Settings
from tests.factories import make_api_key, make_user

KEY = "P9NiFoyLeZu2bZNvvuQPDWsd"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.sqlite'}",
        storage_path=tmp_path / "storage",
        database_pool_size=1,
        database_max_overflow=0,
    )


async def test_a_request_recording_its_key_holds_one_connection(
    client: httpx2.AsyncClient, session: AsyncSession
) -> None:
    await make_user(session, user_id=1)
    await make_api_key(session, key=KEY, user_id=1)
    await session.commit()
    await session.close()

    response = await asyncio.wait_for(
        client.get("/keys/current", headers={"Zotero-API-Key": KEY}), timeout=10
    )

    assert response.status_code == 200
