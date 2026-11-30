"""Who is sent an attachment's ``lastRead``, and how.

Upstream serves it as the integer it stores, for personal libraries only --
the desktop keeps a group attachment's in a synced setting instead -- and only
to clients able to read it. Zotero 7 and 8 refuse an item carrying a field they
do not know, so every sync of an account shared with a newer client failed on
each attachment that newer client had opened.
"""

from typing import Any

import httpx2
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from altero.models import Library, LibraryType
from altero.serializers import last_read_visible
from altero.services.auth import get_library
from tests.factories import make_api_key, make_group, make_item, make_user

KEY = "P9NiFoyLeZu2bZNvvuQPDWsd"
AUTH = {"Zotero-API-Key": KEY}
OPENED = "1785524654"

ZOTERO_8 = "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Zotero/8.0.5"
ZOTERO_9 = "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Zotero/9.0.1"


@pytest.mark.parametrize(
    ("user_agent", "schema", "visible"),
    [
        (ZOTERO_9, "45", True),
        ("", None, True),
        (ZOTERO_8, "45", False),
        (ZOTERO_8.replace("8.0.5", "7.0.15"), None, False),
        (ZOTERO_9, "41", False),
        ("Zotero/1.0 (Android)", "43", False),
        ("Zotero/1.0 (Android)", None, False),
        ("Zotero/1.0 (Android)", "44", True),
        ("Zotero/8.0 (iOS)", "45", True),
    ],
)
def test_the_clients_that_are_sent_it(user_agent: str, schema: str | None, visible: bool) -> None:
    assert last_read_visible(user_agent, schema) is visible


@pytest.fixture
async def library(session: AsyncSession) -> Library:
    await make_user(session, user_id=1)
    await make_api_key(session, key=KEY, user_id=1, all_groups_read=True)
    library = await get_library(session, LibraryType.USER, 1)
    await make_item(
        session,
        library,
        key="READ2345",
        item_type="attachment",
        fields={"linkMode": "imported_file", "lastRead": OPENED},
    )
    await session.commit()
    return library


async def data(client: httpx2.AsyncClient, path: str, **headers: str) -> dict[str, Any]:
    response = await client.get(path, headers=AUTH | headers)
    assert response.status_code == 200, response.text
    return dict(response.json()["data"])


async def test_it_is_served_as_a_number(client: httpx2.AsyncClient, library: Library) -> None:
    served = await data(client, "/users/1/items/READ2345", **{"User-Agent": ZOTERO_9})

    assert served["lastRead"] == int(OPENED)


async def test_zotero_8_is_not_sent_it(client: httpx2.AsyncClient, library: Library) -> None:
    served = await data(
        client, "/users/1/items/READ2345", **{"User-Agent": ZOTERO_8, "Zotero-Schema-Version": "45"}
    )

    assert "lastRead" not in served


async def test_a_listing_leaves_it_out_too(client: httpx2.AsyncClient, library: Library) -> None:
    response = await client.get("/users/1/items", headers=AUTH | {"User-Agent": ZOTERO_8})

    assert all("lastRead" not in entry["data"] for entry in response.json())


async def test_a_group_attachment_does_not_carry_it(
    client: httpx2.AsyncClient, session: AsyncSession, library: Library
) -> None:
    group = await make_group(session, group_id=7, owner_id=1)
    await make_item(
        session,
        group,
        key="GRUP2345",
        item_type="attachment",
        fields={"linkMode": "imported_file", "lastRead": OPENED},
    )
    await session.commit()

    served = await data(client, "/groups/7/items/GRUP2345")

    assert "lastRead" not in served
