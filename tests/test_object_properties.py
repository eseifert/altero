"""Collection and saved-search properties, held to upstream's validators.

An unknown property was dropped without a word, and a search condition was
stored however it arrived: a list as its Python spelling, an extra property
ignored, a value longer than the column upstream gives it.
"""

from typing import Any

import httpx2
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from altero.models import Library, LibraryType
from altero.services.auth import get_library
from tests.factories import make_api_key, make_user

KEY = "P9NiFoyLeZu2bZNvvuQPDWsd"
AUTH = {"Zotero-API-Key": KEY}
TITLE = {"condition": "title", "operator": "contains", "value": "x"}


@pytest.fixture
async def library(session: AsyncSession) -> Library:
    await make_user(session, user_id=1)
    await make_api_key(session, key=KEY, user_id=1)
    library = await get_library(session, LibraryType.USER, 1)
    await session.commit()
    return library


async def failure(client: httpx2.AsyncClient, path: str, body: dict[str, Any]) -> str:
    response = (await client.post(path, headers=AUTH, json=[body])).json()
    assert response["failed"], response
    return str(response["failed"]["0"]["message"])


async def test_a_collection_property_upstream_does_not_know_is_refused(
    client: httpx2.AsyncClient, library: Library
) -> None:
    message = await failure(client, "/users/1/collections", {"name": "x", "colour": "red"})

    assert message == "Invalid property 'colour'"


async def test_a_search_property_upstream_does_not_know_is_refused(
    client: httpx2.AsyncClient, library: Library
) -> None:
    message = await failure(
        client, "/users/1/searches", {"name": "s", "conditions": [TITLE], "colour": "red"}
    )

    assert message == "Invalid property 'colour'"


@pytest.mark.parametrize(
    ("condition", "message"),
    [
        (TITLE | {"required": "true"}, "Invalid property 'required' for search condition"),
        (TITLE | {"value": ["x"]}, "'value' must be a string"),
        ({"condition": "title", "operator": "contains"}, "'value' property not provided"),
        (TITLE | {"condition": ""}, "Search condition cannot be empty"),
        (TITLE | {"operator": ""}, "Search operator cannot be empty"),
        (TITLE | {"value": "x" * 256}, "Search value cannot be longer than 255 characters"),
    ],
)
async def test_a_search_condition_upstream_would_not_store_is_refused(
    client: httpx2.AsyncClient, library: Library, condition: dict[str, Any], message: str
) -> None:
    found = await failure(client, "/users/1/searches", {"name": "s", "conditions": [condition]})

    assert found.startswith(message)


async def test_the_desktop_s_search_is_kept(client: httpx2.AsyncClient, library: Library) -> None:
    """Condition names and operators are the client's; upstream checks only
    their shape, so a mode suffix the desktop adds is kept."""
    condition = {"condition": "title/regexp", "operator": "contains", "value": ""}

    body = (
        await client.post(
            "/users/1/searches", headers=AUTH, json=[{"name": "s", "conditions": [condition]}]
        )
    ).json()

    assert body["successful"]["0"]["data"]["conditions"] == [condition]
