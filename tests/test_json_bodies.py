"""A request body that is not JSON a database can take is a 400.

``request.json()`` raised whatever the parser raised, and that reached the
client as a 500: an empty body, one cut short, nesting deep enough to exhaust
the stack, or a lone UTF-16 surrogate, which ``JSON.stringify`` writes for a
string cut in the middle of an emoji. Upstream's ``jsonDecode`` answers all of
them with ``400 "JSON Error: ..."``.
"""

import httpx2
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from altero.api.jsonbody import MAX_DEPTH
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


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (b"", "Syntax error, malformed JSON"),
        (b'[{"itemType":', "Syntax error, malformed JSON"),
        (b"[" * 200_000, "Maximum stack depth exceeded"),
        (b'[{"itemType": "book", "title": "\\ud83d"}]', "Single unpaired UTF-16 surrogate"),
        (b'["\xc3"]', "Malformed UTF-8 characters"),
    ],
)
@pytest.mark.parametrize("path", ["/users/1/items", "/users/1/collections", "/users/1/settings"])
async def test_a_body_that_cannot_be_read_is_a_400(
    client: httpx2.AsyncClient, library: Library, path: str, body: bytes, message: str
) -> None:
    response = await client.post(path, headers=JSON, content=body)

    assert response.status_code == 400
    assert response.text.startswith("JSON Error: ")
    assert message in response.text


async def test_nesting_is_held_to_upstream_s_depth(
    client: httpx2.AsyncClient, library: Library
) -> None:
    deep = "[" * MAX_DEPTH + "]" * MAX_DEPTH
    deeper = "[" * (MAX_DEPTH + 1) + "]" * (MAX_DEPTH + 1)

    within = await client.post("/users/1/items", headers=JSON, content=deep)
    beyond = await client.post("/users/1/items", headers=JSON, content=deeper)

    assert "JSON Error" not in within.text
    assert beyond.text == "JSON Error: Maximum stack depth exceeded"


async def test_a_whole_emoji_is_stored(client: httpx2.AsyncClient, library: Library) -> None:
    response = await client.post(
        "/users/1/items", headers=JSON, content=b'[{"itemType": "book", "title": "\\ud83d\\udcda"}]'
    )

    assert response.json()["successful"]["0"]["data"]["title"] == "\N{BOOKS}"
