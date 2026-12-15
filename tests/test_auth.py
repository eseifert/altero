"""Credential handling and the key and group endpoints, over HTTP."""

import httpx2
from sqlalchemy.ext.asyncio import AsyncSession

from tests.factories import make_api_key, make_group, make_user

KEY = "P9NiFoyLeZu2bZNvvuQPDWsd"


async def _setup(session: AsyncSession) -> None:
    await make_user(session, user_id=1, username="octocat", display_name="Mona Lisa")
    await make_api_key(session, key=KEY, user_id=1)


async def test_the_api_key_header_authenticates(
    client: httpx2.AsyncClient, session: AsyncSession
) -> None:
    await _setup(session)

    response = await client.get("/users/1/groups", headers={"Zotero-API-Key": KEY})

    assert response.status_code == 200


async def test_a_bearer_token_authenticates(
    client: httpx2.AsyncClient, session: AsyncSession
) -> None:
    await _setup(session)

    response = await client.get("/users/1/groups", headers={"Authorization": f"Bearer {KEY}"})

    assert response.status_code == 200


async def test_the_bearer_scheme_is_matched_case_insensitively(
    client: httpx2.AsyncClient, session: AsyncSession
) -> None:
    await _setup(session)

    response = await client.get("/users/1/groups", headers={"Authorization": f"bearer {KEY}"})

    assert response.status_code == 200


async def test_the_key_query_parameter_authenticates(
    client: httpx2.AsyncClient, session: AsyncSession
) -> None:
    await _setup(session)

    response = await client.get(f"/users/1/groups?key={KEY}")

    assert response.status_code == 200


async def test_a_header_and_query_parameter_that_differ_are_refused(
    client: httpx2.AsyncClient, session: AsyncSession
) -> None:
    """Upstream's words: neither is taken over the other."""
    await _setup(session)

    response = await client.get("/users/1/groups?key=WRONG", headers={"Zotero-API-Key": KEY})

    assert response.status_code == 400
    assert response.text == "Zotero-API-Key header and 'key' parameter differ"


async def test_a_header_and_query_parameter_may_agree(
    client: httpx2.AsyncClient, session: AsyncSession
) -> None:
    await _setup(session)

    response = await client.get(f"/users/1/groups?key={KEY}", headers={"Zotero-API-Key": KEY})

    assert response.status_code == 200


async def test_an_unknown_key_is_rejected(
    client: httpx2.AsyncClient, session: AsyncSession
) -> None:
    await _setup(session)

    response = await client.get("/users/1/groups", headers={"Zotero-API-Key": "NOPE"})

    assert response.status_code == 403
    assert response.text == "Invalid key"
    assert response.headers["content-type"].startswith("text/plain")


async def test_a_missing_key_is_rejected(client: httpx2.AsyncClient, session: AsyncSession) -> None:
    await _setup(session)

    response = await client.get("/users/1/groups")

    assert response.status_code == 403


async def test_a_non_bearer_authorization_header_is_ignored(
    client: httpx2.AsyncClient, session: AsyncSession
) -> None:
    await _setup(session)

    response = await client.get("/users/1/groups", headers={"Authorization": f"Basic {KEY}"})

    assert response.status_code == 403


async def test_a_key_cannot_list_another_users_groups(
    client: httpx2.AsyncClient, session: AsyncSession
) -> None:
    await _setup(session)
    await make_user(session, user_id=2, username="other")

    response = await client.get("/users/2/groups", headers={"Zotero-API-Key": KEY})

    assert response.status_code == 403


async def test_groups_are_listed_for_their_member(
    client: httpx2.AsyncClient, session: AsyncSession
) -> None:
    await make_user(session, user_id=1, username="octocat", display_name="Mona Lisa")
    # A key that may read groups: one that may not is shown none of them.
    await make_api_key(session, key=KEY, user_id=1, all_groups_read=True)
    await make_group(session, group_id=100, owner_id=1, name="Research")

    response = await client.get("/users/1/groups", headers={"Zotero-API-Key": KEY})

    assert response.status_code == 200
    (group,) = response.json()
    assert group["id"] == 100
    assert group["data"]["name"] == "Research"
    assert group["data"]["owner"] == 1
    assert group["links"]["self"]["href"].endswith("/groups/100")


async def test_one_group_is_readable_by_a_key_that_covers_it(
    client: httpx2.AsyncClient, session: AsyncSession
) -> None:
    await make_user(session, user_id=1, username="octocat", display_name="Mona Lisa")
    await make_api_key(session, key=KEY, user_id=1, all_groups_read=True)
    await make_group(session, group_id=100, owner_id=1, name="Research")

    response = await client.get("/groups/100", headers={"Zotero-API-Key": KEY})

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == 100
    assert body["data"]["name"] == "Research"
    assert response.headers["Last-Modified-Version"] == "0"


async def test_a_public_group_is_readable_without_a_key(
    client: httpx2.AsyncClient, session: AsyncSession
) -> None:
    await _setup(session)
    await make_group(session, group_id=100, owner_id=1, name="Open", public=True)

    response = await client.get("/groups/100")

    assert response.status_code == 200
    assert response.json()["data"]["name"] == "Open"


async def test_a_group_the_caller_cannot_read_is_not_confirmed_to_exist(
    client: httpx2.AsyncClient, session: AsyncSession
) -> None:
    """403 would tell a stranger which private groups exist. Upstream's own
    check answers 404, and so does this. A key that does not cover groups is
    such a stranger even to its owner's own groups."""
    await _setup(session)
    await make_user(session, user_id=2, username="other")
    await make_group(session, group_id=100, owner_id=2, name="Theirs")

    response = await client.get("/groups/100", headers={"Zotero-API-Key": KEY})

    assert response.status_code == 404


async def test_groups_of_other_users_are_not_listed(
    client: httpx2.AsyncClient, session: AsyncSession
) -> None:
    await _setup(session)
    await make_user(session, user_id=2, username="other")
    await make_group(session, group_id=100, owner_id=2, name="Theirs")

    response = await client.get("/users/1/groups", headers={"Zotero-API-Key": KEY})

    assert response.json() == []


async def test_a_key_describes_its_own_access(
    client: httpx2.AsyncClient, session: AsyncSession
) -> None:
    await _setup(session)

    response = await client.get(f"/keys/{KEY}", headers={"Zotero-API-Key": KEY})

    assert response.status_code == 200
    body = response.json()
    assert body["key"] == KEY
    assert body["userID"] == 1
    assert body["username"] == "octocat"
    assert body["displayName"] == "Mona Lisa"
    assert body["access"]["user"] == {
        "library": True,
        "files": True,
        "notes": True,
        "write": True,
    }


async def test_naming_a_key_in_the_path_is_enough_to_describe_it(
    client: httpx2.AsyncClient, session: AsyncSession
) -> None:
    """As upstream: the key is its own credential, wherever it is presented."""
    await _setup(session)

    response = await client.get(f"/keys/{KEY}")

    assert response.status_code == 200
    assert response.json()["key"] == KEY


async def test_an_unknown_key_is_not_found(
    client: httpx2.AsyncClient, session: AsyncSession
) -> None:
    await _setup(session)

    response = await client.get("/keys/NOSUCHKEY0000000000000000")

    assert response.status_code == 404
    assert response.text == "Key 'NOSUCHKEY0000000000000000' not found"


async def test_a_suspended_accounts_key_is_not_described(
    client: httpx2.AsyncClient, session: AsyncSession
) -> None:
    from datetime import UTC, datetime

    from altero.models import User

    await _setup(session)
    user = await session.get(User, 1)
    assert user is not None
    user.disabled_at = datetime.now(UTC).replace(tzinfo=None)
    await session.commit()

    response = await client.get(f"/keys/{KEY}")

    assert response.status_code == 403


async def test_naming_a_key_in_the_path_is_enough_to_revoke_it(
    client: httpx2.AsyncClient, session: AsyncSession
) -> None:
    await _setup(session)

    response = await client.delete(f"/keys/{KEY}")

    assert response.status_code == 204
    assert (await client.get("/users/1/groups", headers={"Zotero-API-Key": KEY})).status_code == 403
    assert (await client.delete(f"/keys/{KEY}")).text == f"Key '{KEY}' does not exist"


async def test_group_defaults_appear_in_the_key_description(
    client: httpx2.AsyncClient, session: AsyncSession
) -> None:
    await make_user(session, user_id=1)
    await make_api_key(session, key=KEY, user_id=1, all_groups_read=True, all_groups_write=True)

    response = await client.get(f"/keys/{KEY}", headers={"Zotero-API-Key": KEY})

    assert response.json()["access"]["groups"]["all"] == {"library": True, "write": True}


async def test_every_response_carries_the_api_version(
    client: httpx2.AsyncClient, session: AsyncSession
) -> None:
    await _setup(session)

    response = await client.get("/users/1/groups", headers={"Zotero-API-Key": KEY})

    assert response.headers["Zotero-API-Version"] == "3"
