"""NUL characters in synced text.

A request body has them removed before anything reads it, as on zotero.org,
with the other control characters (``test_json_bodies.py``). PostgreSQL refuses
a NUL in text and the whole statement with it, so one stray character failed
every object in a batch with a 500, and the desktop sent the same batch again on
each sync; what does not come from a body -- a query, text altero extracts from
a file -- has it removed there, on PostgreSQL alone.

Run on SQLite always and on PostgreSQL with ``ALTERO_TEST_POSTGRES_URL``, which
must name a database of its own: its tables are dropped.
"""

import os
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI

from altero.app import create_app
from altero.db import Base
from altero.models import LibraryType
from altero.services.auth import get_library
from altero.settings import Settings
from tests.factories import make_api_key, make_user

POSTGRES_URL = os.environ.get("ALTERO_TEST_POSTGRES_URL")
KEY = "P9NiFoyLeZu2bZNvvuQPDWsd"
JSON = {"Zotero-API-Key": KEY, "Content-Type": "application/json"}


@pytest.fixture(
    params=[
        "sqlite",
        pytest.param(
            "postgresql",
            marks=pytest.mark.skipif(
                not POSTGRES_URL, reason="ALTERO_TEST_POSTGRES_URL is not set"
            ),
        ),
    ]
)
def settings(request: pytest.FixtureRequest, tmp_path: Path) -> Settings:
    url = f"sqlite+aiosqlite:///{tmp_path / 'test.sqlite'}"
    if request.param == "postgresql":
        assert POSTGRES_URL
        url = POSTGRES_URL
    return Settings(database_url=url, storage_path=tmp_path / "storage")


@pytest.fixture
async def app(settings: Settings) -> AsyncIterator[FastAPI]:
    application = create_app(settings)
    async with application.state.database.engine.begin() as connection:
        await connection.run_sync(Base.metadata.drop_all)
        await connection.run_sync(Base.metadata.create_all)
    async with application.state.database.session_factory() as session:
        await make_user(session, user_id=1)
        await make_api_key(session, key=KEY, user_id=1)
        await get_library(session, LibraryType.USER, 1)
        await session.commit()
    yield application
    await application.state.database.dispose()


def stored(settings: Settings, text: str) -> str:
    """What a backend keeps of ``text`` sent in a body: on any, none of its NULs."""
    return text.replace("\x00", "")


async def post(client: httpx2.AsyncClient, kind: str, *objects: dict[str, Any]) -> dict[str, Any]:
    response = await client.post(f"/users/1/{kind}", headers=JSON, json=list(objects))
    assert response.status_code == 200, response.text
    body = dict(response.json())
    assert body["failed"] == {}, body["failed"]
    return body


async def test_an_item_with_a_nul_is_kept_with_the_rest_of_its_batch(
    client: httpx2.AsyncClient, settings: Settings
) -> None:
    body = await post(
        client,
        "items",
        {"itemType": "book", "title": "Unremarkable"},
        {
            "itemType": "book",
            "title": "Before\x00after",
            "creators": [{"creatorType": "author", "name": "Ada\x00"}],
            "tags": [{"tag": "ta\x00g"}],
        },
    )

    item = await client.get(f"/users/1/items/{body['successful']['1']['key']}", headers=JSON)
    data = item.json()["data"]
    assert data["title"] == stored(settings, "Before\x00after")
    assert data["creators"][0]["name"] == stored(settings, "Ada\x00")
    assert data["tags"][0]["tag"] == stored(settings, "ta\x00g")


async def test_tags_with_one_are_created_together_and_found_again(
    client: httpx2.AsyncClient, settings: Settings
) -> None:
    """On PostgreSQL the stored name is not the one asked for, so lookups miss it."""
    tags = [{"tag": "ta\x00g"}, {"tag": "au\x00to", "type": 1}, {"tag": "plain"}]
    body = await post(
        client, "items", {"itemType": "book", "tags": tags}, {"itemType": "book", "tags": tags}
    )

    for index in ("0", "1"):
        item = await client.get(f"/users/1/items/{body['success'][index]}", headers=JSON)
        names = sorted((tag["tag"], tag.get("type", 0)) for tag in item.json()["data"]["tags"])
        assert names == sorted(
            [(stored(settings, "ta\x00g"), 0), (stored(settings, "au\x00to"), 1), ("plain", 0)]
        )
    listing = (await client.get("/users/1/tags", headers=JSON)).json()
    assert len(listing) == 3


async def test_notes_collections_and_searches_take_one_too(
    client: httpx2.AsyncClient, settings: Settings
) -> None:
    note = await post(client, "items", {"itemType": "note", "note": "<p>a\x00b</p>"})
    collection = await post(client, "collections", {"name": "Shelf\x00"})
    search = await post(
        client,
        "searches",
        {
            "name": "Find",
            "conditions": [{"condition": "title", "operator": "contains", "value": "x\x00"}],
        },
    )

    key = note["successful"]["0"]["key"]
    assert (await client.get(f"/users/1/items/{key}", headers=JSON)).json()["data"][
        "note"
    ] == stored(settings, "<p>a\x00b</p>")
    collection_key = collection["successful"]["0"]["key"]
    search_key = search["successful"]["0"]["key"]
    shelf = (await client.get(f"/users/1/collections/{collection_key}", headers=JSON)).json()
    found = (await client.get(f"/users/1/searches/{search_key}", headers=JSON)).json()
    assert shelf["data"]["name"] == stored(settings, "Shelf\x00")
    assert found["data"]["conditions"][0]["value"] == stored(settings, "x\x00")


async def test_full_text_takes_one(client: httpx2.AsyncClient, settings: Settings) -> None:
    attachment = await post(
        client,
        "items",
        {"itemType": "attachment", "linkMode": "imported_file", "contentType": "application/pdf"},
    )
    key = attachment["successful"]["0"]["key"]

    response = await client.put(
        f"/users/1/items/{key}/fulltext",
        headers=JSON,
        json={"content": "page\x00text", "indexedPages": 1, "totalPages": 1},
    )

    assert response.status_code == 204, response.text
    content = (await client.get(f"/users/1/items/{key}/fulltext", headers=JSON)).json()
    assert content["content"] == stored(settings, "page\x00text")


@pytest.mark.parametrize(
    "path",
    [
        "/users/1/items?q=%00",
        "/users/1/items?tag=%00",
        "/users/1/items?itemKey=%00",
        "/users/1/tags?q=a%00",
    ],
)
async def test_a_query_with_one_is_answered(client: httpx2.AsyncClient, path: str) -> None:
    assert (await client.get(path, headers=JSON)).status_code == 200


@pytest.mark.parametrize("path", ["/users/1/items/A%00AAAAAA", "/users/1/tags/a%00"])
async def test_a_name_with_one_is_not_found(client: httpx2.AsyncClient, path: str) -> None:
    assert (await client.get(path, headers=JSON)).status_code == 404
