"""Field values and notes longer than upstream stores.

Upstream refuses a field value past 65,535 bytes and a note past 500,000
characters with a 413. altero stored both, so a library synced here could not
be synced to zotero.org, and the desktop's message for the case, which names the
field or the note and offers to show the item, never appeared.
"""

import httpx2
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from altero.models import Library, LibraryType
from altero.services.auth import get_library
from tests.factories import make_api_key, make_user

KEY = "P9NiFoyLeZu2bZNvvuQPDWsd"
JSON = {"Zotero-API-Key": KEY, "Content-Type": "application/json"}


@pytest.fixture
async def library(session: AsyncSession) -> Library:
    await make_user(session, user_id=1)
    await make_api_key(session, key=KEY, user_id=1)
    library = await get_library(session, LibraryType.USER, 1)
    await session.commit()
    return library


async def post(client: httpx2.AsyncClient, item: dict) -> dict:
    response = await client.post("/users/1/items", headers=JSON, json=[item])
    assert response.status_code == 200, response.text
    return response.json()


async def test_a_field_value_past_the_limit_is_refused_as_desktop_reads_it(
    client: httpx2.AsyncClient, library: Library
) -> None:
    body = await post(
        client, {"key": "ABCD2345", "version": 0, "itemType": "book", "title": "a" * 65536}
    )

    failure = body["failed"]["0"]
    assert failure["code"] == 413
    assert failure["message"].startswith(f"Title field value '{'a' * 50}…' too long for item ")
    assert failure["message"].endswith("/ABCD2345'")
    assert failure["data"] == {"field": "Title", "value": "a" * 50 + "…"}


async def test_a_field_is_measured_in_bytes(client: httpx2.AsyncClient, library: Library) -> None:
    """32,768 characters of "é" are 65,536 bytes."""
    body = await post(
        client, {"itemType": "book", "abstractNote": "\N{LATIN SMALL LETTER E WITH ACUTE}" * 32768}
    )

    assert body["failed"]["0"]["code"] == 413
    assert body["failed"]["0"]["data"]["field"] == "Abstract"


async def test_a_field_at_the_limit_is_kept(client: httpx2.AsyncClient, library: Library) -> None:
    body = await post(client, {"itemType": "book", "title": "a" * 65535})

    assert body["successful"]["0"]["data"]["title"] == "a" * 65535


async def test_a_note_past_the_limit_is_refused_as_desktop_reads_it(
    client: httpx2.AsyncClient, library: Library
) -> None:
    """The desktop recognises the message by `Note '…' too long for item`."""
    note = "<p>The minutes</p>" + "x" * 500_000

    body = await post(client, {"key": "NXTE2345", "version": 0, "itemType": "note", "note": note})

    failure = body["failed"]["0"]
    assert failure["code"] == 413, failure["message"][:200]
    assert failure["message"].startswith("Note 'The minutes")
    assert "...' too long for item '" in failure["message"]


async def test_a_note_is_measured_in_characters(
    client: httpx2.AsyncClient, library: Library
) -> None:
    note = "\N{LATIN SMALL LETTER E WITH ACUTE}" * 500_000

    body = await post(client, {"itemType": "note", "note": note})

    assert body["successful"]["0"]["data"]["note"] == note
