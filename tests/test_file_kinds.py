"""Full text and files only for items that can have them.

Full text was stored for a book, and a file could be uploaded for a link:
bytes registered against an attachment that names a file elsewhere, served to
clients that never asked. Upstream answers 404 for full text on anything but a
file attachment, and 400 for an upload to a link.
"""

import httpx2
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from altero.models import Library, LibraryType
from altero.services.auth import get_library
from tests.factories import make_api_key, make_user

KEY = "P9NiFoyLeZu2bZNvvuQPDWsd"
AUTH = {"Zotero-API-Key": KEY}


@pytest.fixture
async def library(session: AsyncSession) -> Library:
    await make_user(session, user_id=1)
    await make_api_key(session, key=KEY, user_id=1)
    library = await get_library(session, LibraryType.USER, 1)
    await session.commit()
    return library


async def made(client: httpx2.AsyncClient, item: dict) -> str:
    body = (await client.post("/users/1/items", headers=AUTH, json=[item])).json()
    assert body["failed"] == {}, body["failed"]
    return str(body["successful"]["0"]["key"])


LINK = {"itemType": "attachment", "linkMode": "linked_url", "url": "https://example.org"}
LINKED_FILE = {"itemType": "attachment", "linkMode": "linked_file", "path": "/a.pdf"}
TEXT = {"content": "words", "indexedChars": 5, "totalChars": 5}


@pytest.mark.parametrize("item", [{"itemType": "book"}, LINK])
async def test_full_text_is_not_there_for_what_has_no_file(
    client: httpx2.AsyncClient, library: Library, item: dict
) -> None:
    key = await made(client, item)

    written = await client.put(f"/users/1/items/{key}/fulltext", headers=AUTH, json=TEXT)

    assert written.status_code == 404


async def test_full_text_of_a_linked_file_is_kept(
    client: httpx2.AsyncClient, library: Library
) -> None:
    """The desktop indexes a linked file it can read."""
    key = await made(client, LINKED_FILE)

    written = await client.put(f"/users/1/items/{key}/fulltext", headers=AUTH, json=TEXT)

    assert written.status_code == 204


async def test_a_batch_refuses_full_text_for_a_regular_item(
    client: httpx2.AsyncClient, library: Library
) -> None:
    key = await made(client, {"itemType": "book"})
    version = (await client.get("/users/1/items", headers=AUTH)).headers["Last-Modified-Version"]

    body = (
        await client.post(
            "/users/1/fulltext",
            headers=AUTH | {"If-Unmodified-Since-Version": version},
            json=[{"key": key, **TEXT}],
        )
    ).json()

    assert body["failed"]["0"]["message"] == "Full-text content can only be added for attachments"


@pytest.mark.parametrize("item", [LINK, LINKED_FILE])
async def test_no_file_is_uploaded_for_a_link(
    client: httpx2.AsyncClient, library: Library, item: dict
) -> None:
    key = await made(client, item)

    response = await client.post(
        f"/users/1/items/{key}/file",
        headers=AUTH | {"If-None-Match": "*"},
        data={"md5": "0" * 32, "filename": "a.pdf", "filesize": "1", "mtime": "1"},
    )

    assert response.status_code == 400
    assert response.text == "Cannot upload file for linked file/URL attachment item"
