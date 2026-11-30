"""Settings in a group library that only its administrators may change.

How a group renames attachment files is the group's policy. The desktop hides
the control from ordinary members, and upstream refuses their writes with 403
("Only group admins can change setting ..."), while altero let any member's key
change it.
"""

from typing import Any

import httpx2
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from altero.models import Library
from tests.factories import make_api_key, make_group, make_user

ADMIN = {"Zotero-API-Key": "AdminKeyAdminKeyAdminKey"}
MEMBER = {"Zotero-API-Key": "MemberKeyMemberKeyMember"}
POLICY = "attachmentRenameTemplate"


@pytest.fixture
async def group(session: AsyncSession) -> Library:
    await make_user(session, user_id=1, username="ada")
    await make_user(session, user_id=2, username="bob")
    await make_api_key(
        session, key=ADMIN["Zotero-API-Key"], user_id=1, all_groups_read=True, all_groups_write=True
    )
    await make_api_key(
        session,
        key=MEMBER["Zotero-API-Key"],
        user_id=2,
        all_groups_read=True,
        all_groups_write=True,
    )
    return await make_group(session, group_id=100, owner_id=1, members={2: "member"})


async def version(client: httpx2.AsyncClient) -> str:
    response = await client.get("/groups/100/settings", headers=ADMIN)
    return response.headers["Last-Modified-Version"]


async def stored(client: httpx2.AsyncClient) -> dict[str, Any]:
    return dict((await client.get("/groups/100/settings", headers=ADMIN)).json())


async def test_a_member_cannot_put_one(client: httpx2.AsyncClient, group: Library) -> None:
    response = await client.put(
        f"/groups/100/settings/{POLICY}",
        headers=MEMBER | {"If-Unmodified-Since-Version": await version(client)},
        json={"value": "{{ title }}"},
    )

    assert response.status_code == 403
    assert response.text == f"Only group admins can change setting '{POLICY}'"
    assert POLICY not in await stored(client)


async def test_a_member_s_batch_fails_only_that_setting(
    client: httpx2.AsyncClient, group: Library
) -> None:
    response = await client.post(
        "/groups/100/settings",
        headers=MEMBER,
        json={POLICY: {"value": "{{ title }}"}, "tagColors": {"value": [{"name": "a"}]}},
    )

    assert response.status_code == 200
    assert response.json()["failed"]["0"]["code"] == 403
    assert response.json()["failed"]["0"]["key"] == POLICY
    settings = await stored(client)
    assert POLICY not in settings
    assert "tagColors" in settings


async def test_a_member_cannot_delete_one(client: httpx2.AsyncClient, group: Library) -> None:
    await client.put(
        f"/groups/100/settings/{POLICY}",
        headers=ADMIN | {"If-Unmodified-Since-Version": await version(client)},
        json={"value": "{{ title }}"},
    )

    response = await client.delete(
        f"/groups/100/settings?settingKey={POLICY}",
        headers=MEMBER | {"If-Unmodified-Since-Version": await version(client)},
    )

    assert response.status_code == 403
    assert POLICY in await stored(client)


async def test_an_admin_still_can(client: httpx2.AsyncClient, group: Library) -> None:
    response = await client.put(
        f"/groups/100/settings/{POLICY}",
        headers=ADMIN | {"If-Unmodified-Since-Version": await version(client)},
        json={"value": "{{ title }}"},
    )

    assert response.status_code == 204
    assert (await stored(client))[POLICY]["value"] == "{{ title }}"
