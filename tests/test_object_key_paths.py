"""Invalid object keys and paths below a key.

Dataserver 59f0b0b answers 404 for an item, collection or saved-search key that
is not a valid key, and for any path below a valid one except an item's
``children``, whatever the method. The paths are those of its own
``object.test.js``.
"""

import httpx2
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from altero.models import Library, LibraryType
from altero.services.auth import get_library
from tests.factories import make_api_key, make_user

KEY = "P9NiFoyLeZu2bZNvvuQPDWsd"
JSON = {"Zotero-API-Key": KEY, "Content-Type": "application/json"}

BODIES = {
    "items": {"itemType": "book", "title": "A"},
    "collections": {"name": "A"},
    "searches": {
        "name": "A",
        "conditions": [{"condition": "title", "operator": "contains", "value": "A"}],
    },
}


@pytest.fixture
async def library(session: AsyncSession) -> Library:
    await make_user(session, user_id=1)
    await make_api_key(session, key=KEY, user_id=1)
    library = await get_library(session, LibraryType.USER, 1)
    await session.commit()
    return library


async def made(client: httpx2.AsyncClient, kind: str) -> str:
    response = await client.post(f"/users/1/{kind}", headers=JSON, json=[BODIES[kind]])
    assert response.json()["failed"] == {}, response.text
    return str(response.json()["successful"]["0"]["key"])


@pytest.mark.parametrize(
    "path",
    [
        "items/10.5788/foo?start=0",
        "items/12/K",
        "items/junk",
        "items/abcd2345",
        "items/junk/children",
        "collections/junk",
        "collections/junk/items",
        "collections/junk/items/top",
        "searches/junk",
        "searches/junk/x",
    ],
)
async def test_an_invalid_key_is_not_found(
    client: httpx2.AsyncClient, library: Library, path: str
) -> None:
    response = await client.get(f"/users/1/{path}", headers=JSON)

    assert response.status_code == 404


@pytest.mark.parametrize("subpath", ["bogus", "top", "trash"])
@pytest.mark.parametrize("kind", ["items", "collections", "searches"])
async def test_an_unknown_path_below_a_key_is_not_found(
    client: httpx2.AsyncClient, library: Library, kind: str, subpath: str
) -> None:
    key = await made(client, kind)

    response = await client.get(f"/users/1/{kind}/{key}/{subpath}", headers=JSON)

    assert response.status_code == 404


@pytest.mark.parametrize("version", ["0", "5"])
@pytest.mark.parametrize("method", ["PUT", "PATCH"])
@pytest.mark.parametrize("kind", ["items", "collections", "searches"])
async def test_writing_to_an_invalid_key_is_not_found(
    client: httpx2.AsyncClient, library: Library, kind: str, method: str, version: str
) -> None:
    """Including a creation, which would otherwise fail on the key itself."""
    response = await client.request(
        method,
        f"/users/1/{kind}/abcd2345",
        headers={**JSON, "If-Unmodified-Since-Version": version},
        json=BODIES[kind],
    )

    assert response.status_code == 404, response.text


@pytest.mark.parametrize("kind", ["items", "collections", "searches"])
async def test_deleting_an_invalid_key_is_not_found(
    client: httpx2.AsyncClient, library: Library, kind: str
) -> None:
    response = await client.delete(
        f"/users/1/{kind}/abcd2345", headers={**JSON, "If-Unmodified-Since-Version": "0"}
    )

    assert response.status_code == 404
