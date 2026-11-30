"""Setting values, held to upstream's ``checkSettingValue``.

Any value was stored for any setting, so tag colours that were not a list, or
a page index that was not one, reached every client of the library. Names
upstream does not know are still accepted, with any value: a desktop release
can add a setting before this server knows it.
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


@pytest.fixture
async def library(session: AsyncSession) -> Library:
    await make_user(session, user_id=1)
    await make_api_key(session, key=KEY, user_id=1)
    library = await get_library(session, LibraryType.USER, 1)
    await session.commit()
    return library


async def put(client: httpx2.AsyncClient, name: str, body: dict[str, Any]) -> httpx2.Response:
    version = (await client.get("/users/1/settings", headers=AUTH)).headers["Last-Modified-Version"]
    return await client.post(
        "/users/1/settings",
        headers=AUTH | {"If-Unmodified-Since-Version": version},
        json={name: body},
    )


@pytest.mark.parametrize(
    ("name", "value", "message"),
    [
        ("tagColors", "red", "'value' must be an array"),
        ("tagColors", [], "'value' array cannot be empty"),
        ("feeds", [], "'value' must be an object"),
        ("autoRenameFiles", "true", "'value' must be a boolean"),
        ("lastPageIndex_u_ABCD2345", True, "'value' must be an integer, string, or decimal"),
        ("lastPageIndex_u_ABCD2345", 12.25, "Decimal value must be to one decimal place"),
        ("lastPageIndex_u_ABCD2345", 101.0, "Decimal value must be between 0 and 100"),
        ("lastRead_g1_ABCD2345", "1700000000", "'value' must be an integer"),
        ("attachmentRenameTemplate", "", "'value' cannot be empty"),
        ("tagColors", [{"name": "x" * 30000}], "'value' cannot be longer than 30000"),
    ],
)
async def test_a_value_upstream_would_refuse_is_refused(
    client: httpx2.AsyncClient, library: Library, name: str, value: Any, message: str
) -> None:
    response = await put(client, name, {"value": value})

    assert response.status_code == 400
    assert response.text.startswith(message)


async def test_a_property_besides_the_value_is_refused(
    client: httpx2.AsyncClient, library: Library
) -> None:
    response = await put(client, "tagColors", {"value": [{"name": "a"}], "colour": "red"})

    assert response.status_code == 400
    assert response.text == "Invalid property 'colour'"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("tagColors", [{"name": "important", "color": "#FF0000"}]),
        ("lastPageIndex_u_ABCD2345", 12.5),
        ("lastPageIndex_u_ABCD2345", "epubcfi(/6/4)"),
        ("someSettingFromANewerDesktop", {"anything": True}),
    ],
)
async def test_what_the_desktop_writes_is_kept(
    client: httpx2.AsyncClient, library: Library, name: str, value: Any
) -> None:
    response = await put(client, name, {"value": value})

    assert response.status_code == 204, response.text
