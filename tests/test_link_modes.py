"""Which link modes an attachment may have, and how they are stored.

Upstream keeps a link mode as a number, so it accepts any spelling of the five
names and serves the lower-case one back; anything else is refused with a 400,
as is a new attachment that names no link mode at all.
"""

from typing import Any

import httpx2
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from altero.models import ApiKey, Library, LibraryType
from altero.services.auth import get_library
from tests.factories import make_api_key, make_group, make_item, make_user

KEY = "P9NiFoyLeZu2bZNvvuQPDWsd"
JSON = {"Zotero-API-Key": KEY, "Content-Type": "application/json"}


@pytest.fixture
async def library(session: AsyncSession) -> Library:
    await make_user(session, user_id=1)
    await make_api_key(session, key=KEY, user_id=1)
    library = await get_library(session, LibraryType.USER, 1)
    await session.commit()
    return library


async def post(client: httpx2.AsyncClient, item: dict[str, Any]) -> dict[str, Any]:
    response = await client.post("/users/1/items", headers=JSON, json=[item])
    assert response.status_code == 200, response.text
    return dict(response.json())


@pytest.mark.parametrize("link_mode", ["bogus", 5, ""])
async def test_an_unknown_link_mode_is_refused(
    client: httpx2.AsyncClient, library: Library, link_mode: Any
) -> None:
    body = await post(client, {"itemType": "attachment", "linkMode": link_mode})

    assert body["successful"] == {}
    assert body["failed"]["0"]["code"] == 400
    assert body["failed"]["0"]["message"] == f"'{link_mode}' is not a valid linkMode"


async def test_a_link_mode_is_stored_in_lower_case(
    client: httpx2.AsyncClient, library: Library
) -> None:
    body = await post(
        client, {"itemType": "attachment", "linkMode": "Linked_URL", "url": "https://a.example"}
    )

    assert body["failed"] == {}
    key = body["successful"]["0"]["key"]
    stored = await client.get(f"/users/1/items/{key}", headers=JSON)
    assert stored.json()["data"]["linkMode"] == "linked_url"


async def test_a_new_attachment_needs_a_link_mode(
    client: httpx2.AsyncClient, library: Library
) -> None:
    body = await post(client, {"itemType": "attachment", "title": "Nothing"})

    assert body["successful"] == {}
    assert body["failed"]["0"]["code"] == 400
    assert body["failed"]["0"]["message"] == "'linkMode' property not provided"


class TestLinkedFilesInGroups:
    """Upstream's `setAttachmentField` refuses a linked file outside a personal library.

    The desktop throws on saving one in a group (`Zotero.Item._initSave`), so a
    group item another client stored that way stopped every member's sync.
    """

    MESSAGE = "Linked files can only be added to user libraries"

    @pytest.fixture
    async def group(self, session: AsyncSession, library: Library) -> Library:
        api_key = await session.scalar(select(ApiKey).where(ApiKey.key == KEY))
        assert api_key is not None
        api_key.all_groups_read = api_key.all_groups_write = True
        await session.commit()
        return await make_group(session, group_id=100, owner_id=1)

    async def test_creating_one_is_refused(
        self, client: httpx2.AsyncClient, group: Library
    ) -> None:
        response = await client.post(
            "/groups/100/items",
            headers=JSON,
            json=[{"itemType": "attachment", "linkMode": "linked_file", "path": "attachments:a"}],
        )

        assert response.json()["failed"]["0"]["code"] == 400
        assert response.json()["failed"]["0"]["message"] == self.MESSAGE

    async def test_changing_an_attachment_property_of_one_is_refused(
        self, client: httpx2.AsyncClient, session: AsyncSession, group: Library
    ) -> None:
        # Stored by an earlier altero, before this was refused.
        item = await make_item(
            session,
            group,
            item_type="attachment",
            fields={"linkMode": "linked_file", "path": "attachments:a"},
        )

        response = await client.patch(
            f"/groups/100/items/{item.key}",
            headers=JSON | {"If-Unmodified-Since-Version": str(item.version)},
            json={"path": "attachments:b"},
        )

        assert response.status_code == 400
        assert response.text == self.MESSAGE

    async def test_one_already_stored_can_still_be_trashed(
        self, client: httpx2.AsyncClient, session: AsyncSession, group: Library
    ) -> None:
        item = await make_item(
            session,
            group,
            item_type="attachment",
            fields={"linkMode": "linked_file", "path": "attachments:a"},
        )

        response = await client.patch(
            f"/groups/100/items/{item.key}",
            headers=JSON | {"If-Unmodified-Since-Version": str(item.version)},
            json={"deleted": True},
        )

        assert response.status_code == 204, response.text

    async def test_a_personal_library_still_takes_one(
        self, client: httpx2.AsyncClient, group: Library
    ) -> None:
        body = await post(
            client, {"itemType": "attachment", "linkMode": "linked_file", "path": "attachments:a"}
        )

        assert body["failed"] == {}
