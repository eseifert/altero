"""How deep into a listing ``start`` may go.

Since dataserver 56b69d3 upstream refuses a listing whose ``start`` is beyond
50,000 with a 400 that points at version-based syncing, because each page of a
deep offset scans every row before it. A request naming one object is not a
listing and is not held to it. The desktop client never pages that far: it
syncs by version and names the objects it wants.
"""

import httpx2
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from altero.models import Library, LibraryType
from altero.query import MAX_LIST_START
from altero.services.auth import get_library
from tests.factories import make_api_key, make_item, make_user

KEY = "P9NiFoyLeZu2bZNvvuQPDWsd"
AUTH = {"Zotero-API-Key": KEY}

LISTINGS = [
    "/users/1/items",
    "/users/1/items/top",
    "/users/1/items?format=keys",
    "/users/1/collections",
    "/users/1/searches",
    "/users/1/tags",
    "/users/1/groups",
    "/users/1/items/ABCD2345/children",
    "/users/1/items/ABCD2345/tags",
]


@pytest.fixture
async def library(session: AsyncSession) -> Library:
    await make_user(session, user_id=1)
    await make_api_key(session, key=KEY, user_id=1)
    library = await get_library(session, LibraryType.USER, 1)
    await make_item(session, library, key="ABCD2345")
    await session.commit()
    return library


def at(path: str, start: int) -> str:
    return f"{path}{'&' if '?' in path else '?'}start={start}"


@pytest.mark.parametrize("path", LISTINGS)
async def test_a_listing_beyond_the_limit_is_refused(
    client: httpx2.AsyncClient, library: Library, path: str
) -> None:
    response = await client.get(at(path, MAX_LIST_START + 1), headers=AUTH)

    assert response.status_code == 400
    assert response.text == (
        "'start' cannot be greater than 50000. To retrieve all data in a library, "
        "use version-based syncing: https://www.zotero.org/support/dev/web_api/v3/syncing"
    )


@pytest.mark.parametrize("path", LISTINGS)
async def test_a_listing_at_the_limit_is_answered(
    client: httpx2.AsyncClient, library: Library, path: str
) -> None:
    response = await client.get(at(path, MAX_LIST_START), headers=AUTH)

    assert response.status_code == 200, response.text


async def test_one_object_is_not_a_listing(client: httpx2.AsyncClient, library: Library) -> None:
    response = await client.get(at("/users/1/items/ABCD2345", MAX_LIST_START + 1), headers=AUTH)

    assert response.status_code == 200, response.text
