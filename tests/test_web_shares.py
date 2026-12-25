"""Sharing one collection by link.

The longest-running request in this space -- "Share a collection, not an entire
library?" has been open since 2008 -- answered as a page rather than as sync,
because as sync it would mean lying to a client about what a library holds.
These tests hold the four things that decision rests on:

**It is not sync.** No API key reaches any of it, no library version moves when
a link is made or revoked, and nothing about a share appears in any v3 answer.

**The link decides what it reaches, and the reader cannot widen it.** The
collection and the library come out of the token; the only parameter that
narrows anything is resolved against the shared subtree, so a key from
elsewhere in the library answers 404.

**Revoked, expired, never-was and trashed are one answer.** All four are 404,
because they are the same fact from the reader's side, and telling them apart
would turn the link into a way of asking which tokens are real.

**Making one takes write access.** Giving a collection away is a decision about
the library rather than a use of it.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import httpx2
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from altero.models import CollectionShare, ItemField, Library, MemberPermission, User
from altero.services import groups
from tests import factories
from tests.test_web_routes import PASSWORD, csrf_headers, register


async def sign_in_as(client: httpx2.AsyncClient, session: AsyncSession, username: str) -> User:
    """Put another account on this instance and sign the browser in as it.

    Not `register`: registration closes once an account exists, so every
    account after the first arrives the way `altero user add` makes one.
    """
    from altero.services import admin, passwords

    user = await admin.create_user(session, username=username)
    user.password_hash = passwords.hash_password(PASSWORD)
    await session.commit()

    response = await client.post(
        "/web/auth/login", json={"username": username, "password": PASSWORD}
    )
    assert response.status_code == 200
    return user


async def personal_library(client: httpx2.AsyncClient) -> int:
    return int((await client.get("/web/libraries")).json()[0]["id"])


@pytest.fixture
async def ada(client: httpx2.AsyncClient) -> httpx2.AsyncClient:
    """One account, signed in, with its personal library."""
    assert (await register(client)).status_code == 201
    return client


async def make_collection(client: httpx2.AsyncClient, library_id: int, name: str) -> str:
    response = await client.post(
        f"/web/libraries/{library_id}/collections",
        json={"name": name},
        headers=csrf_headers(client),
    )
    assert response.status_code == 201, response.text
    return str(response.json()["key"])


async def share(
    client: httpx2.AsyncClient, library_id: int, collection_key: str, **terms: object
) -> dict:
    response = await client.post(
        f"/web/libraries/{library_id}/collections/{collection_key}/shares",
        json=terms,
        headers=csrf_headers(client),
    )
    assert response.status_code == 201, response.text
    return response.json()


def token_of(created: dict) -> str:
    """The token out of the one response that ever carries it."""
    return created["url"].rsplit("/", 1)[-1]


class TestMakingALink:
    async def test_a_link_is_made_and_answers_with_its_url_once(
        self, ada: httpx2.AsyncClient
    ) -> None:
        library_id = await personal_library(ada)
        key = await make_collection(ada, library_id, "Papers")

        created = await share(ada, library_id, key)

        assert created["url"].startswith("http://testserver/app/shared/")
        assert created["collection"] == key

    async def test_the_token_is_never_answered_again(self, ada: httpx2.AsyncClient) -> None:
        """It is not stored anywhere it can be read back, and the list says so
        by not carrying it."""
        library_id = await personal_library(ada)
        key = await make_collection(ada, library_id, "Papers")
        await share(ada, library_id, key)

        listing = (await ada.get(f"/web/libraries/{library_id}/shares")).json()

        assert len(listing["shares"]) == 1
        assert "url" not in listing["shares"][0]
        assert "token" not in listing["shares"][0]

    async def test_only_a_digest_of_the_token_is_stored(
        self, ada: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """As an invitation's: a copy of the database is not a set of links."""
        library_id = await personal_library(ada)
        key = await make_collection(ada, library_id, "Papers")
        token = token_of(await share(ada, library_id, key))

        stored = await session.scalar(select(CollectionShare.token))

        assert stored is not None
        assert token not in stored
        assert (await ada.get(f"/web/shared/{token}")).status_code == 200

    async def test_no_library_version_moves(self, ada: httpx2.AsyncClient) -> None:
        """A share changes no object, so telling every syncing client that
        something happened would be a lie to all of them."""
        library_id = await personal_library(ada)
        key = await make_collection(ada, library_id, "Papers")
        before = (await ada.get("/web/libraries")).json()[0]["version"]

        await share(ada, library_id, key)

        assert (await ada.get("/web/libraries")).json()[0]["version"] == before

    async def test_a_csrf_token_is_required(self, ada: httpx2.AsyncClient) -> None:
        library_id = await personal_library(ada)
        key = await make_collection(ada, library_id, "Papers")

        response = await ada.post(f"/web/libraries/{library_id}/collections/{key}/shares", json={})

        assert response.status_code == 403

    async def test_a_trashed_collection_cannot_be_shared(
        self, ada: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        library_id = await personal_library(ada)
        key = await make_collection(ada, library_id, "Papers")
        library = await session.get(Library, library_id)
        assert library is not None
        collection = await factories.get_collection_by_key(session, library, key)
        collection.deleted = True
        await session.commit()

        response = await ada.post(
            f"/web/libraries/{library_id}/collections/{key}/shares",
            json={},
            headers=csrf_headers(ada),
        )

        assert response.status_code == 400


class TestWhoMayShare:
    async def test_a_stranger_cannot_share_from_somebody_elses_library(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        assert (await register(client, "ada")).status_code == 201
        library_id = await personal_library(client)
        key = await make_collection(client, library_id, "Papers")
        await client.post("/web/auth/logout", headers=csrf_headers(client))

        await sign_in_as(client, session, "grace")
        response = await client.post(
            f"/web/libraries/{library_id}/collections/{key}/shares",
            json={},
            headers=csrf_headers(client),
        )

        assert response.status_code == 403

    async def test_a_read_only_group_member_cannot_share(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """Giving a collection away is a decision about the library."""
        assert (await register(client, "ada")).status_code == 201
        grace = await sign_in_as(client, session, "grace")

        # Grace's group; Ada is in it and may only read.
        library = await factories.make_group(session, group_id=100, owner_id=grace.id, members={})
        collection = await factories.make_collection(session, library, key="COLLONE1")
        ada = await session.get(User, 1)
        assert ada is not None
        await groups.add_member(session, library, ada, "member", MemberPermission.READ.value)
        await session.commit()

        # …and Ada is the one asking.
        await client.post("/web/auth/logout", headers=csrf_headers(client))
        response = await client.post(
            "/web/auth/login", json={"username": "ada", "password": PASSWORD}
        )
        assert response.status_code == 200

        response = await client.post(
            f"/web/libraries/{library.id}/collections/{collection.key}/shares",
            json={},
            headers=csrf_headers(client),
        )

        assert response.status_code == 403

    async def member_of_graces_group(
        self, client: httpx2.AsyncClient, session: AsyncSession, permission: str
    ) -> tuple[Library, str]:
        """Ada, signed in, in Grace's group at ``permission``, which holds one link."""
        assert (await register(client, "ada")).status_code == 201
        grace = await sign_in_as(client, session, "grace")
        library = await factories.make_group(session, group_id=100, owner_id=grace.id, members={})
        collection = await factories.make_collection(session, library, key="CQLL2345")
        made = await share(client, library.id, collection.key)
        ada = await session.get(User, 1)
        assert ada is not None
        await groups.add_member(session, library, ada, "member", permission)
        await session.commit()
        await client.post("/web/auth/logout", headers=csrf_headers(client))
        signed_in = await client.post(
            "/web/auth/login", json={"username": "ada", "password": PASSWORD}
        )
        assert signed_in.status_code == 200
        return library, str(made["id"])

    async def test_a_member_held_to_their_own_items_cannot_share(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """As they may not change the group's collections, which record no
        author, they may not give one away either. A member held to adding
        may, as they may add a collection."""
        library, _ = await self.member_of_graces_group(client, session, MemberPermission.OWN.value)

        response = await client.post(
            f"/web/libraries/{library.id}/collections/CQLL2345/shares",
            json={},
            headers=csrf_headers(client),
        )

        assert response.status_code == 403

    async def test_a_member_held_to_adding_cannot_revoke_another_s_link(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        _, share_id = await self.member_of_graces_group(client, session, MemberPermission.ADD.value)

        response = await client.delete(f"/web/shares/{share_id}", headers=csrf_headers(client))

        assert response.status_code == 403

    async def test_an_ordinary_member_still_shares(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        library, _ = await self.member_of_graces_group(
            client, session, MemberPermission.INHERIT.value
        )

        response = await client.post(
            f"/web/libraries/{library.id}/collections/CQLL2345/shares",
            json={},
            headers=csrf_headers(client),
        )

        assert response.status_code == 201


class TestReadingOne:
    async def test_the_page_describes_the_collection(self, ada: httpx2.AsyncClient) -> None:
        library_id = await personal_library(ada)
        key = await make_collection(ada, library_id, "Papers")
        token = token_of(await share(ada, library_id, key))

        body = (await ada.get(f"/web/shared/{token}")).json()

        assert body["collection"] == "Papers"
        assert body["numItems"] == 0

    async def test_it_answers_with_no_cookie_at_all(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """The point of a link: it can be sent to somebody with no account."""
        assert (await register(client, "ada")).status_code == 201
        library_id = await personal_library(client)
        key = await make_collection(client, library_id, "Papers")
        token = token_of(await share(client, library_id, key))

        client.cookies.clear()
        response = await client.get(f"/web/shared/{token}")

        assert response.status_code == 200

    async def test_the_items_of_the_collection_are_listed(
        self, ada: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        library_id = await personal_library(ada)
        key = await make_collection(ada, library_id, "Papers")
        library = await session.get(Library, library_id)
        assert library is not None
        collection = await factories.get_collection_by_key(session, library, key)
        item = await factories.make_item(session, library, fields={"title": "Inside"})
        await factories.file_item(session, collection, item)
        await factories.make_item(session, library, fields={"title": "Outside"})

        token = token_of(await share(ada, library_id, key))
        listing = (await ada.get(f"/web/shared/{token}/items")).json()

        assert [entry["data"]["title"] for entry in listing["items"]] == ["Inside"]

    async def test_the_trash_is_never_shown(
        self, ada: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """A shared collection is somebody's reading list, and what they threw
        away is not on it."""
        library_id = await personal_library(ada)
        key = await make_collection(ada, library_id, "Papers")
        library = await session.get(Library, library_id)
        assert library is not None
        collection = await factories.get_collection_by_key(session, library, key)
        trashed = await factories.make_item(
            session, library, fields={"title": "Gone"}, deleted=True
        )
        await factories.file_item(session, collection, trashed)

        token = token_of(await share(ada, library_id, key))
        listing = (await ada.get(f"/web/shared/{token}/items")).json()

        assert listing["items"] == []


class TestHowMuchOfTheTree:
    async def test_the_branch_comes_along_by_default(
        self, ada: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        library_id = await personal_library(ada)
        parent = await make_collection(ada, library_id, "Papers")
        library = await session.get(Library, library_id)
        assert library is not None
        above = await factories.get_collection_by_key(session, library, parent)
        below = await factories.make_collection(session, library, name="Drafts", parent=above)
        item = await factories.make_item(session, library, fields={"title": "Nested"})
        await factories.file_item(session, below, item)

        token = token_of(await share(ada, library_id, parent))
        listing = (await ada.get(f"/web/shared/{token}/items")).json()

        assert [entry["data"]["title"] for entry in listing["items"]] == ["Nested"]

    async def test_one_collection_alone_can_be_shared(
        self, ada: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        library_id = await personal_library(ada)
        parent = await make_collection(ada, library_id, "Papers")
        library = await session.get(Library, library_id)
        assert library is not None
        above = await factories.get_collection_by_key(session, library, parent)
        below = await factories.make_collection(session, library, name="Drafts", parent=above)
        item = await factories.make_item(session, library, fields={"title": "Nested"})
        await factories.file_item(session, below, item)

        token = token_of(await share(ada, library_id, parent, subcollections=False))
        listing = (await ada.get(f"/web/shared/{token}/items")).json()

        assert listing["items"] == []

    async def test_the_nested_collections_are_listed_for_the_page(
        self, ada: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        library_id = await personal_library(ada)
        parent = await make_collection(ada, library_id, "Papers")
        library = await session.get(Library, library_id)
        assert library is not None
        above = await factories.get_collection_by_key(session, library, parent)
        await factories.make_collection(session, library, name="Drafts", parent=above)

        token = token_of(await share(ada, library_id, parent))
        body = (await ada.get(f"/web/shared/{token}/collections")).json()

        assert [entry["data"]["name"] for entry in body["collections"]] == ["Drafts"]

    async def test_a_collection_outside_the_share_cannot_be_asked_for(
        self, ada: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """The one parameter that narrows anything is resolved against the
        subtree, so it is never a way out of it."""
        library_id = await personal_library(ada)
        shared = await make_collection(ada, library_id, "Papers")
        elsewhere = await make_collection(ada, library_id, "Private")

        token = token_of(await share(ada, library_id, shared))
        response = await ada.get(f"/web/shared/{token}/items?collection={elsewhere}")

        assert response.status_code == 404

    async def test_a_subcollection_in_the_trash_is_not_shared(
        self, ada: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """The page already left it out of the tree; its items, and the
        collection asked for by key, were still served."""
        library_id = await personal_library(ada)
        parent = await make_collection(ada, library_id, "Papers")
        library = await session.get(Library, library_id)
        assert library is not None
        above = await factories.get_collection_by_key(session, library, parent)
        below = await factories.make_collection(session, library, name="Drafts", parent=above)
        below.deleted = True
        item = await factories.make_item(session, library, key="TRSH2345", fields={"title": "Gone"})
        await factories.file_item(session, below, item)
        await session.commit()

        token = token_of(await share(ada, library_id, parent))
        listing = (await ada.get(f"/web/shared/{token}/items")).json()
        single = await ada.get(f"/web/shared/{token}/items/TRSH2345")
        narrowed = await ada.get(f"/web/shared/{token}/items?collection={below.key}")

        assert listing["items"] == []
        assert single.status_code == 404
        assert narrowed.status_code == 404

    async def test_what_is_nested_in_a_trashed_subcollection_is_not_listed(
        self, ada: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        library_id = await personal_library(ada)
        parent = await make_collection(ada, library_id, "Papers")
        library = await session.get(Library, library_id)
        assert library is not None
        above = await factories.get_collection_by_key(session, library, parent)
        trashed = await factories.make_collection(session, library, name="Drafts", parent=above)
        trashed.deleted = True
        await factories.make_collection(session, library, name="Inside drafts", parent=trashed)
        await factories.make_collection(session, library, name="Kept", parent=above)
        await session.commit()

        token = token_of(await share(ada, library_id, parent))
        body = (await ada.get(f"/web/shared/{token}/collections")).json()

        assert [entry["data"]["name"] for entry in body["collections"]] == ["Kept"]


class TestFiles:
    """Whether the bytes go is a separate answer from whether the metadata does.

    The same separation the desktop client's publishing wizard makes, and for
    the same reason: a reading list is not the same thing to hand out as the
    PDFs.
    """

    async def attach(
        self, client: httpx2.AsyncClient, session: AsyncSession, library_id: int, key: str
    ) -> str:
        """An attachment in the shared collection, with real bytes behind it.

        Uploaded rather than faked, so that a 404 on the file can only be the
        link's answer -- a missing file is a 404 too, and a test that never
        stored one would pass with the rule taken out.
        """
        from altero.services import admin
        from tests.test_files import CONTENT, authorization

        api_key = (await admin.create_api_key(session, username="ada", name="seed")).key
        auth = {"Zotero-API-Key": api_key}

        created = (
            await client.post(
                "/users/1/items",
                headers=auth,
                json=[{"itemType": "attachment", "linkMode": "imported_file", "title": "Moby"}],
            )
        ).json()["successful"]["0"]

        authorized = (
            await client.post(
                f"/users/1/items/{created['key']}/file",
                headers=auth | {"If-None-Match": "*"},
                data=authorization(),
            )
        ).json()
        # A second attachment with the same bytes is handed the stored file.
        if "exists" not in authorized:
            await client.post(authorized["url"], content=CONTENT)
            await client.post(
                f"/users/1/items/{created['key']}/file",
                headers=auth | {"If-None-Match": "*"},
                data={"upload": authorized["uploadKey"]},
            )

        library = await session.get(Library, library_id)
        assert library is not None
        collection = await factories.get_collection_by_key(session, library, key)
        item = await factories.get_item_by_key(session, library, created["key"])
        await factories.file_item(session, collection, item)
        return str(created["key"])

    async def test_a_link_that_carries_files_serves_the_bytes(
        self, ada: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        from tests.test_files import CONTENT

        library_id = await personal_library(ada)
        key = await make_collection(ada, library_id, "Papers")
        item_key = await self.attach(ada, session, library_id, key)

        token = token_of(await share(ada, library_id, key))
        response = await ada.get(
            f"/web/shared/{token}/items/{item_key}/file", follow_redirects=True
        )

        assert response.status_code == 200
        assert response.content == CONTENT

    async def test_a_file_is_shown_at_an_address_without_the_token(
        self, ada: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """A file opened as a page can be somebody else's writing, and a page
        can have the browser tell the next site it links to its own address."""
        library_id = await personal_library(ada)
        key = await make_collection(ada, library_id, "Papers")
        item_key = await self.attach(ada, session, library_id, key)
        token = token_of(await share(ada, library_id, key))

        response = await ada.get(f"/web/shared/{token}/items/{item_key}/file")

        assert response.status_code == 303
        location = response.headers["location"]
        assert token not in location
        assert location.startswith("/web/")
        assert location.endswith(f"/{item_key}/file")

    async def test_a_download_is_answered_directly(
        self, ada: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """Saved rather than shown, so no page ever has the address."""
        from tests.test_files import CONTENT

        library_id = await personal_library(ada)
        key = await make_collection(ada, library_id, "Papers")
        item_key = await self.attach(ada, session, library_id, key)
        token = token_of(await share(ada, library_id, key))

        response = await ada.get(f"/web/shared/{token}/items/{item_key}/file?download=true")

        assert response.status_code == 200
        assert response.content == CONTENT

    async def test_the_address_reaches_that_file_alone(
        self, ada: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        library_id = await personal_library(ada)
        key = await make_collection(ada, library_id, "Papers")
        item_key = await self.attach(ada, session, library_id, key)
        other_key = await self.attach(ada, session, library_id, key)
        token = token_of(await share(ada, library_id, key))
        location = (await ada.get(f"/web/shared/{token}/items/{item_key}/file")).headers["location"]

        *start, expires, signature, _, _ = location.split("/")
        elsewhere = "/".join([*start, expires, signature, other_key, "file"])
        later = "/".join([*start, str(int(expires) + 3600), signature, item_key, "file"])
        forged = "/".join([*start, expires, signature[:-2] + "AA", item_key, "file"])
        garbled = "/".join([*start, expires, "%C3%A9", item_key, "file"])

        assert (await ada.get(location)).status_code == 200
        for address in (elsewhere, later, forged, garbled):
            assert (await ada.get(address)).status_code == 404

    async def test_the_address_goes_with_the_link(
        self, ada: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        library_id = await personal_library(ada)
        key = await make_collection(ada, library_id, "Papers")
        item_key = await self.attach(ada, session, library_id, key)
        created = await share(ada, library_id, key)
        location = (
            await ada.get(f"/web/shared/{token_of(created)}/items/{item_key}/file")
        ).headers["location"]

        await ada.delete(f"/web/shares/{created['id']}", headers=csrf_headers(ada))

        assert (await ada.get(location)).status_code == 404

    async def test_the_address_lasts_a_while(
        self, ada: httpx2.AsyncClient, session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from altero.services import shares

        library_id = await personal_library(ada)
        key = await make_collection(ada, library_id, "Papers")
        item_key = await self.attach(ada, session, library_id, key)
        token = token_of(await share(ada, library_id, key))
        monkeypatch.setattr(shares, "FILE_ADDRESS_LIFETIME", timedelta(seconds=-1))
        location = (await ada.get(f"/web/shared/{token}/items/{item_key}/file")).headers["location"]

        assert (await ada.get(location)).status_code == 404

    async def test_a_metadata_only_link_refuses_the_bytes(
        self, ada: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        library_id = await personal_library(ada)
        key = await make_collection(ada, library_id, "Papers")
        item_key = await self.attach(ada, session, library_id, key)

        token = token_of(await share(ada, library_id, key, files=False))
        response = await ada.get(f"/web/shared/{token}/items/{item_key}/file")

        assert response.status_code == 404

    async def test_a_search_does_not_reach_into_files_that_are_withheld(
        self, ada: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """Finding the item by a phrase of its PDF confirms the phrase."""
        library_id = await personal_library(ada)
        key = await make_collection(ada, library_id, "Papers")
        item_key = await self.attach(ada, session, library_id, key)
        library = await session.get(Library, library_id)
        assert library is not None
        item = await factories.get_item_by_key(session, library, item_key)
        await factories.index_fulltext(session, library, item, "the great leviathan himself")

        found = {}
        for files in (True, False):
            token = token_of(await share(ada, library_id, key, files=files))
            for q in ("leviathan", "Moby"):
                answer = await ada.get(f"/web/shared/{token}/items", params={"q": q})
                found[files, q] = answer.json()["total"]

        assert found == {
            (True, "leviathan"): 1,
            (True, "Moby"): 1,
            (False, "leviathan"): 0,
            (False, "Moby"): 1,
        }

    async def test_the_item_is_still_described(
        self, ada: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """An item whose PDF is not on offer still has one, and a page that hid
        it would be describing a different item than the library holds."""
        library_id = await personal_library(ada)
        key = await make_collection(ada, library_id, "Papers")
        item_key = await self.attach(ada, session, library_id, key)

        token = token_of(await share(ada, library_id, key, files=False))
        response = await ada.get(f"/web/shared/{token}/items/{item_key}")

        assert response.status_code == 200
        assert response.json()["data"]["title"] == "Moby"

    async def test_when_the_owner_last_read_it_is_not(
        self, ada: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        library_id = await personal_library(ada)
        key = await make_collection(ada, library_id, "Papers")
        item_key = await self.attach(ada, session, library_id, key)
        library = await session.get(Library, library_id)
        assert library is not None
        item = await factories.get_item_by_key(session, library, item_key)
        session.add(ItemField(item_id=item.id, field="lastRead", value="1766600000"))
        await session.commit()

        token = token_of(await share(ada, library_id, key))
        one = (await ada.get(f"/web/shared/{token}/items/{item_key}")).json()
        listed = (await ada.get(f"/web/shared/{token}/items")).json()["items"]

        assert "lastRead" not in one["data"]
        assert ["lastRead" in entry["data"] for entry in listed] == [False]


class TestWhenALinkStopsWorking:
    async def test_a_revoked_link_is_gone(self, ada: httpx2.AsyncClient) -> None:
        library_id = await personal_library(ada)
        key = await make_collection(ada, library_id, "Papers")
        created = await share(ada, library_id, key)

        assert (
            await ada.delete(f"/web/shares/{created['id']}", headers=csrf_headers(ada))
        ).status_code == 204
        assert (await ada.get(f"/web/shared/{token_of(created)}")).status_code == 404

    async def test_an_expired_link_is_gone(
        self, ada: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        library_id = await personal_library(ada)
        key = await make_collection(ada, library_id, "Papers")
        created = await share(ada, library_id, key)

        record = await session.scalar(select(CollectionShare))
        assert record is not None
        record.expires = datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=1)
        await session.commit()

        assert (await ada.get(f"/web/shared/{token_of(created)}")).status_code == 404

    async def test_a_trashed_collection_is_the_same_answer(
        self, ada: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """Somebody clearing out their library should not leave a page behind."""
        library_id = await personal_library(ada)
        key = await make_collection(ada, library_id, "Papers")
        created = await share(ada, library_id, key)

        library = await session.get(Library, library_id)
        assert library is not None
        collection = await factories.get_collection_by_key(session, library, key)
        collection.deleted = True
        await session.commit()

        assert (await ada.get(f"/web/shared/{token_of(created)}")).status_code == 404

    async def test_a_token_that_never_was_is_the_same_answer(
        self, client: httpx2.AsyncClient
    ) -> None:
        assert (await client.get("/web/shared/nothing-like-a-real-token")).status_code == 404

    async def test_deleting_the_collection_takes_its_links(
        self, ada: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """A link to something that no longer exists must stop existing at the
        moment the thing it pointed at did."""
        library_id = await personal_library(ada)
        key = await make_collection(ada, library_id, "Papers")
        created = await share(ada, library_id, key)

        removed = await ada.delete(
            f"/web/libraries/{library_id}/collections/{key}", headers=csrf_headers(ada)
        )
        assert removed.status_code == 204

        assert (await ada.get(f"/web/shared/{token_of(created)}")).status_code == 404
        assert await session.scalar(select(CollectionShare)) is None

    async def test_an_expiry_in_the_past_is_refused(self, ada: httpx2.AsyncClient) -> None:
        library_id = await personal_library(ada)
        key = await make_collection(ada, library_id, "Papers")

        response = await ada.post(
            f"/web/libraries/{library_id}/collections/{key}/shares",
            json={"expires": "2000-01-01T00:00:00Z"},
            headers=csrf_headers(ada),
        )

        assert response.status_code == 400


class TestWhenItsMakerLosesTheRight:
    """A link is access somebody granted on their own authority, so it lasts as
    long as that authority does: a member who could no longer make it takes it
    with them. The owner's link is the control, and survives each change."""

    async def links_in_graces_group(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> tuple[Library, User, User, str, str]:
        assert (await register(client, "ada")).status_code == 201
        grace = await sign_in_as(client, session, "grace")
        library = await factories.make_group(session, group_id=100, owner_id=grace.id, members={})
        collection = await factories.make_collection(session, library, key="CQLL2345")
        graces = token_of(await share(client, library.id, collection.key))
        ada = await session.get(User, 1)
        assert ada is not None
        await groups.add_member(session, library, ada, "member", MemberPermission.INHERIT.value)
        await session.commit()
        await client.post("/web/auth/logout", headers=csrf_headers(client))
        await client.post("/web/auth/login", json={"username": "ada", "password": PASSWORD})
        adas = token_of(await share(client, library.id, collection.key))
        return library, grace, ada, graces, adas

    async def answers(self, client: httpx2.AsyncClient, *tokens: str) -> list[int]:
        return [(await client.get(f"/web/shared/{token}")).status_code for token in tokens]

    @pytest.mark.parametrize(
        "change",
        ["removed", MemberPermission.READ.value, MemberPermission.OWN.value, "admins edit"],
    )
    async def test_their_links_stop_working(
        self, client: httpx2.AsyncClient, session: AsyncSession, change: str
    ) -> None:
        library, grace, ada, graces, adas = await self.links_in_graces_group(client, session)
        assert await self.answers(client, graces, adas) == [200, 200]

        if change == "removed":
            await groups.remove_member(session, library, ada)
        elif change == "admins edit":
            group = await groups.get_group(session, library)
            await groups.update_group(
                session, library, group, {"libraryEditing": "admins"}, actor=grace, replace=False
            )
        else:
            await groups.set_permission(session, library, ada, change)
        await session.commit()

        assert await self.answers(client, graces, adas) == [200, 404]

    async def test_a_member_who_may_still_make_one_keeps_theirs(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        library, _, ada, graces, adas = await self.links_in_graces_group(client, session)

        await groups.set_permission(session, library, ada, MemberPermission.ADD.value)
        await groups.set_role(session, library, ada, "admin")
        await session.commit()

        assert await self.answers(client, graces, adas) == [200, 200]

    async def test_a_suspended_makers_links_pause_with_the_account(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """Suspension stops every credential the account holds, and a link is
        one it handed out. Like its keys, the links work again once it is
        re-enabled: suspending is not revoking."""
        from altero.services import admin

        _, grace, _, graces, adas = await self.links_in_graces_group(client, session)

        await admin.set_disabled(session, grace, disabled=True)
        assert await self.answers(client, graces, adas) == [404, 200]

        await admin.set_disabled(session, grace, disabled=False)
        assert await self.answers(client, graces, adas) == [200, 200]


class TestChangingOne:
    async def test_the_terms_can_be_narrowed(self, ada: httpx2.AsyncClient) -> None:
        library_id = await personal_library(ada)
        key = await make_collection(ada, library_id, "Papers")
        created = await share(ada, library_id, key)

        response = await ada.patch(
            f"/web/shares/{created['id']}", json={"files": False}, headers=csrf_headers(ada)
        )

        assert response.status_code == 200
        assert response.json()["files"] is False

    async def test_an_expiry_can_be_cleared(self, ada: httpx2.AsyncClient) -> None:
        """`null` cannot be told from "not mentioned" in a partial write, so
        clearing one is said in a word."""
        library_id = await personal_library(ada)
        key = await make_collection(ada, library_id, "Papers")
        created = await share(ada, library_id, key, expires="2099-01-01T00:00:00Z")
        assert created["expires"] is not None

        response = await ada.patch(
            f"/web/shares/{created['id']}", json={"neverExpires": True}, headers=csrf_headers(ada)
        )

        assert response.json()["expires"] is None


class TestTheV3ApiIsUntouched:
    async def test_no_key_reaches_a_share(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """The whole reason this is a page and not a permission."""
        await factories.make_user(session)
        await factories.make_api_key(session, key="P9NiFoyLeZu2bZNvvuQPDWsd")

        for path in ("/web/libraries/1/shares", "/web/shares/1"):
            response = await client.get(
                path, headers={"Zotero-API-Key": "P9NiFoyLeZu2bZNvvuQPDWsd"}
            )
            assert response.status_code in (401, 403, 405), path


class TestTheCostOfALink:
    async def test_reading_through_a_link_counts_nothing(
        self, app: Any, ada: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """Whether a link reaches an item is a membership test, not a listing with a total."""
        from tests.test_query_counts import capture_sql

        library_id = await personal_library(ada)
        key = await make_collection(ada, library_id, "Papers")
        item_key = await TestFiles().attach(ada, session, library_id, key)
        token = token_of(await share(ada, library_id, key))

        with capture_sql(app) as statements:
            response = await ada.get(f"/web/shared/{token}/items/{item_key}")

        assert response.status_code == 200
        # The rendering counts the item's children; nothing counts a listing.
        totals = [s for s in statements if "count(" in s.lower() and "FROM (SELECT" in s]
        assert not totals, "\n\n".join(totals)

    async def test_listing_links_reads_their_collections_once(
        self, app: Any, ada: httpx2.AsyncClient
    ) -> None:
        from tests.test_query_counts import capture_sql

        library_id = await personal_library(ada)
        for name in ("One", "Two", "Three"):
            await share(ada, library_id, await make_collection(ada, library_id, name))

        with capture_sql(app) as statements:
            response = await ada.get(f"/web/libraries/{library_id}/shares")

        assert len(response.json()["shares"]) == 3
        assert len([s for s in statements if "FROM collections" in s]) == 1
