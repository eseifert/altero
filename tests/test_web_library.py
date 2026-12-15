"""Reading a library through the web interface's own endpoints."""

from typing import Any

import httpx2
from sqlalchemy.ext.asyncio import AsyncSession

from altero.services import admin
from tests import factories
from tests.test_web_routes import csrf_headers, register


class TestLibraries:
    async def test_the_personal_library_is_listed(self, client: httpx2.AsyncClient) -> None:
        await register(client)

        response = await client.get("/web/libraries")

        assert response.status_code == 200
        assert [library["type"] for library in response.json()] == ["user"]

    async def test_it_needs_a_session(self, client: httpx2.AsyncClient) -> None:
        assert (await client.get("/web/libraries")).status_code == 401

    async def test_another_user_s_library_is_not_listed(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await register(client)
        await admin.create_user(session, username="grace")

        libraries = (await client.get("/web/libraries")).json()

        assert all(library["ownerId"] == 1 for library in libraries)


class TestItems:
    async def test_an_empty_library_lists_nothing_and_says_so(
        self, client: httpx2.AsyncClient
    ) -> None:
        await register(client)
        library_id = (await client.get("/web/libraries")).json()[0]["id"]

        response = await client.get(f"/web/libraries/{library_id}/items")

        assert response.status_code == 200
        assert response.json() == {"total": 0, "libraryVersion": 0, "items": []}

    async def test_items_come_back_in_the_v3_shape(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """Same serialiser as the sync API, so there is one idea of an item."""
        await register(client)
        key = await admin.create_api_key(session, username="ada", name="seed")
        await client.post(
            "/users/1/items",
            headers={"Zotero-API-Key": key.key},
            json=[{"itemType": "book", "title": "Structure and Interpretation"}],
        )
        library_id = (await client.get("/web/libraries")).json()[0]["id"]

        body = (await client.get(f"/web/libraries/{library_id}/items")).json()

        assert body["total"] == 1
        assert body["items"][0]["data"]["title"] == "Structure and Interpretation"
        assert body["items"][0]["data"]["itemType"] == "book"
        assert "key" in body["items"][0]

    async def test_another_user_s_library_is_refused(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await register(client)
        grace = await admin.create_user(session, username="grace")
        from sqlalchemy import select

        from altero.models import Library, LibraryType

        other = await session.scalar(
            select(Library).where(Library.type == LibraryType.USER, Library.owner_id == grace.id)
        )
        assert other is not None

        response = await client.get(f"/web/libraries/{other.id}/items")

        assert response.status_code == 403

    async def test_a_missing_library_is_404(self, client: httpx2.AsyncClient) -> None:
        await register(client)

        assert (await client.get("/web/libraries/9999/items")).status_code == 404

    async def test_an_absurd_limit_is_refused_rather_than_served(
        self, client: httpx2.AsyncClient
    ) -> None:
        await register(client)
        library_id = (await client.get("/web/libraries")).json()[0]["id"]

        response = await client.get(f"/web/libraries/{library_id}/items?limit=10000")

        assert response.status_code == 400

    async def test_signing_out_ends_access_to_the_library(self, client: httpx2.AsyncClient) -> None:
        await register(client)
        await client.post("/web/auth/logout", headers=csrf_headers(client))

        assert (await client.get("/web/libraries")).status_code == 401


class TestBrowsing:
    """The reads the interface needs beyond a flat list of items."""

    async def _seed(self, client: httpx2.AsyncClient, session: AsyncSession) -> tuple[int, str]:
        """Register, then fill a library through the v3 API. Returns the library and key."""
        await register(client)
        key = await admin.create_api_key(session, username="ada", name="seed")
        library_id = (await client.get("/web/libraries")).json()[0]["id"]
        return library_id, key.key

    async def test_collections_come_back_as_a_whole_tree(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        library_id, key = await self._seed(client, session)
        auth = {"Zotero-API-Key": key}
        created = (
            await client.post("/users/1/collections", headers=auth, json=[{"name": "Papers"}])
        ).json()["successful"]["0"]
        await client.post(
            "/users/1/collections",
            headers=auth,
            json=[{"name": "Drafts", "parentCollection": created["key"]}],
        )

        body = (await client.get(f"/web/libraries/{library_id}/collections")).json()

        assert body["total"] == 2
        names = {entry["data"]["name"]: entry for entry in body["collections"]}
        assert names["Papers"]["meta"]["numCollections"] == 1
        assert names["Drafts"]["data"]["parentCollection"] == created["key"]

    async def test_items_can_be_narrowed_to_a_collection(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        library_id, key = await self._seed(client, session)
        auth = {"Zotero-API-Key": key}
        collection = (
            await client.post("/users/1/collections", headers=auth, json=[{"name": "Papers"}])
        ).json()["successful"]["0"]
        await client.post(
            "/users/1/items",
            headers=auth,
            json=[
                {"itemType": "book", "title": "In it", "collections": [collection["key"]]},
                {"itemType": "book", "title": "Not in it"},
            ],
        )

        body = (
            await client.get(f"/web/libraries/{library_id}/items?collection={collection['key']}")
        ).json()

        assert [entry["data"]["title"] for entry in body["items"]] == ["In it"]

    async def test_the_trash_is_its_own_scope(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        library_id, key = await self._seed(client, session)
        auth = {"Zotero-API-Key": key}
        await client.post(
            "/users/1/items",
            headers=auth,
            json=[
                {"itemType": "book", "title": "Discarded", "deleted": 1},
                {"itemType": "book", "title": "Kept"},
            ],
        )

        listed = (await client.get(f"/web/libraries/{library_id}/items")).json()
        trashed = (await client.get(f"/web/libraries/{library_id}/items?scope=trash")).json()

        assert [entry["data"]["title"] for entry in listed["items"]] == ["Kept"]
        assert [entry["data"]["title"] for entry in trashed["items"]] == ["Discarded"]

    async def test_my_publications_is_its_own_scope(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """The row Zotero's own sidebar has, which the browser now offers too."""
        library_id, key = await self._seed(client, session)
        await client.post(
            "/users/1/items",
            headers={"Zotero-API-Key": key},
            json=[
                {"itemType": "book", "title": "Published", "inPublications": True},
                {"itemType": "book", "title": "Private"},
            ],
        )

        published = (
            await client.get(f"/web/libraries/{library_id}/items?scope=publications")
        ).json()

        assert [entry["data"]["title"] for entry in published["items"]] == ["Published"]

    async def test_a_group_has_no_publications(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """Publishing is something an account does with its own library. The
        sidebar does not draw the row for a group, and the endpoint refuses it
        rather than answering with an empty list that means something else."""
        await register(client)
        group = await factories.make_group(session, group_id=50, owner_id=1, members={})

        response = await client.get(f"/web/libraries/{group.id}/items?scope=publications")

        assert response.status_code == 400

    async def test_unfiled_items_are_the_ones_in_no_collection(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        library_id, key = await self._seed(client, session)
        auth = {"Zotero-API-Key": key}
        collection = (
            await client.post(
                f"/web/libraries/{library_id}/collections",
                json={"name": "Papers"},
                headers=csrf_headers(client),
            )
        ).json()
        await client.post(
            "/users/1/items",
            headers=auth,
            json=[
                {"itemType": "book", "title": "Filed", "collections": [collection["key"]]},
                {"itemType": "book", "title": "Loose"},
            ],
        )

        body = (await client.get(f"/web/libraries/{library_id}/items?scope=unfiled")).json()

        assert [entry["data"]["title"] for entry in body["items"]] == ["Loose"]

    async def test_the_trash_is_not_unfiled(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """Something thrown away is not something waiting to be filed."""
        library_id, key = await self._seed(client, session)
        await client.post(
            "/users/1/items",
            headers={"Zotero-API-Key": key},
            json=[{"itemType": "book", "title": "Discarded", "deleted": 1}],
        )

        body = (await client.get(f"/web/libraries/{library_id}/items?scope=unfiled")).json()

        assert body["items"] == []

    async def test_duplicates_are_found_by_identifier(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """Two records with one DOI are the same work, whatever else differs."""
        library_id, key = await self._seed(client, session)
        await client.post(
            "/users/1/items",
            headers={"Zotero-API-Key": key},
            json=[
                {"itemType": "journalArticle", "title": "A study", "DOI": "10.1000/xyz"},
                {
                    "itemType": "journalArticle",
                    "title": "A study of things",
                    "DOI": "https://doi.org/10.1000/XYZ",
                },
                {"itemType": "book", "title": "Alone"},
            ],
        )

        body = (await client.get(f"/web/libraries/{library_id}/items?scope=duplicates")).json()

        assert sorted(entry["data"]["title"] for entry in body["items"]) == [
            "A study",
            "A study of things",
        ]

    async def test_duplicates_need_more_than_a_shared_title(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """ "Introduction" is a title many works have; a creator or a year has
        to stand behind it."""
        library_id, key = await self._seed(client, session)
        await client.post(
            "/users/1/items",
            headers={"Zotero-API-Key": key},
            json=[
                {
                    "itemType": "book",
                    "title": "Introduction",
                    "date": "1999",
                    "creators": [{"creatorType": "author", "firstName": "A", "lastName": "Zhao"}],
                },
                {
                    "itemType": "book",
                    "title": "Introduction",
                    "date": "2020",
                    "creators": [{"creatorType": "author", "firstName": "B", "lastName": "Lee"}],
                },
            ],
        )

        body = (await client.get(f"/web/libraries/{library_id}/items?scope=duplicates")).json()

        assert body["items"] == []

    async def test_a_title_and_a_creator_are_enough(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        library_id, key = await self._seed(client, session)
        await client.post(
            "/users/1/items",
            headers={"Zotero-API-Key": key},
            json=[
                {
                    "itemType": "book",
                    "title": "The Art of Computer Programming",
                    "creators": [{"creatorType": "author", "firstName": "D", "lastName": "Knuth"}],
                },
                {
                    "itemType": "bookSection",
                    "title": "the art of computer programming.",
                    "creators": [
                        {"creatorType": "author", "firstName": "Donald", "lastName": "knuth"}
                    ],
                },
            ],
        )

        body = (await client.get(f"/web/libraries/{library_id}/items?scope=duplicates")).json()

        assert len(body["items"]) == 2

    async def test_recently_read_follows_the_attachments(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """`lastRead` is what the client writes when it closes a reader, and
        the row lists the item that was read rather than the file."""
        import time

        library_id, key = await self._seed(client, session)
        auth = {"Zotero-API-Key": key}
        made = (
            await client.post(
                "/users/1/items",
                headers=auth,
                json=[
                    {"itemType": "book", "title": "Read lately"},
                    {"itemType": "book", "title": "Not opened"},
                ],
            )
        ).json()
        parent = made["successful"]["0"]["key"]
        await client.post(
            "/users/1/items",
            headers=auth,
            json=[
                {
                    "itemType": "attachment",
                    "linkMode": "linked_url",
                    "title": "The PDF",
                    "url": "http://example.org/a.pdf",
                    "parentItem": parent,
                    "lastRead": int(time.time()) - 3600,
                }
            ],
        )

        body = (await client.get(f"/web/libraries/{library_id}/items?scope=recentlyread")).json()

        assert [entry["data"]["title"] for entry in body["items"]] == ["Read lately"]

    async def test_recently_read_forgets_what_was_read_long_ago(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        import time

        library_id, key = await self._seed(client, session)
        auth = {"Zotero-API-Key": key}
        parent = (
            await client.post(
                "/users/1/items", headers=auth, json=[{"itemType": "book", "title": "Last year"}]
            )
        ).json()["successful"]["0"]["key"]
        await client.post(
            "/users/1/items",
            headers=auth,
            json=[
                {
                    "itemType": "attachment",
                    "linkMode": "linked_url",
                    "title": "The PDF",
                    "url": "http://example.org/a.pdf",
                    "parentItem": parent,
                    "lastRead": int(time.time()) - 400 * 24 * 3600,
                }
            ],
        )

        body = (await client.get(f"/web/libraries/{library_id}/items?scope=recentlyread")).json()

        assert body["items"] == []

    async def test_a_search_matches_more_than_the_title(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        library_id, key = await self._seed(client, session)
        await client.post(
            "/users/1/items",
            headers={"Zotero-API-Key": key},
            json=[
                {"itemType": "book", "title": "Whales", "publisher": "Nantucket Press"},
                {"itemType": "book", "title": "Squid"},
            ],
        )

        body = (await client.get(f"/web/libraries/{library_id}/items?q=Nantucket")).json()

        assert [entry["data"]["title"] for entry in body["items"]] == ["Whales"]

    async def test_item_keys_narrow_the_list_to_those_items(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """How the Related section reads the items another one names."""
        library_id, key = await self._seed(client, session)
        written = (
            await client.post(
                "/users/1/items",
                headers={"Zotero-API-Key": key},
                json=[
                    {"itemType": "book", "title": "Whales"},
                    {"itemType": "book", "title": "Squid"},
                    {"itemType": "book", "title": "Krill"},
                ],
            )
        ).json()["successful"]
        parent = written["0"]["key"]
        note = (
            await client.post(
                "/users/1/items",
                headers={"Zotero-API-Key": key},
                json=[{"itemType": "note", "note": "<p>Ink</p>", "parentItem": parent}],
            )
        ).json()["successful"]["0"]["key"]
        wanted = f"{written['1']['key']},{note}"

        body = (
            await client.get(
                f"/web/libraries/{library_id}/items?scope=all&sort=title&itemKey={wanted}"
            )
        ).json()

        assert body["total"] == 2
        assert sorted(entry["key"] for entry in body["items"]) == sorted(wanted.split(","))

    async def test_items_can_be_filtered_by_tag(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        library_id, key = await self._seed(client, session)
        await client.post(
            "/users/1/items",
            headers={"Zotero-API-Key": key},
            json=[
                {"itemType": "book", "title": "Tagged", "tags": [{"tag": "toread"}]},
                {"itemType": "book", "title": "Untagged"},
            ],
        )

        body = (await client.get(f"/web/libraries/{library_id}/items?tag=toread")).json()

        assert [entry["data"]["title"] for entry in body["items"]] == ["Tagged"]

    async def test_tags_are_listed_with_their_counts(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        library_id, key = await self._seed(client, session)
        await client.post(
            "/users/1/items",
            headers={"Zotero-API-Key": key},
            json=[
                {"itemType": "book", "title": "One", "tags": [{"tag": "toread"}]},
                {"itemType": "book", "title": "Two", "tags": [{"tag": "toread"}]},
            ],
        )

        body = (await client.get(f"/web/libraries/{library_id}/tags")).json()

        assert body["tags"] == [{"tag": "toread", "type": 0, "numItems": 2}]
        assert body["colors"] == []

    async def test_tag_colours_come_from_the_synced_setting(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """In the desktop's order, which is the order its keys 1 to 9 assign."""
        library_id, key = await self._seed(client, session)
        colours = [
            {"name": "urgent", "color": "#FF6666"},
            {"name": "toread", "color": "#5FB236"},
        ]
        written = await client.put(
            "/users/1/settings/tagColors",
            headers={"Zotero-API-Key": key},
            json={"value": colours},
        )
        assert written.status_code == 204

        body = (await client.get(f"/web/libraries/{library_id}/tags")).json()

        assert body["colors"] == colours

    async def test_one_item_is_readable_on_its_own(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        library_id, key = await self._seed(client, session)
        created = (
            await client.post(
                "/users/1/items",
                headers={"Zotero-API-Key": key},
                json=[{"itemType": "book", "title": "Alone"}],
            )
        ).json()["successful"]["0"]

        body = (await client.get(f"/web/libraries/{library_id}/items/{created['key']}")).json()

        assert body["data"]["title"] == "Alone"

    async def test_child_notes_and_attachments_are_listed(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        library_id, key = await self._seed(client, session)
        auth = {"Zotero-API-Key": key}
        parent = (
            await client.post(
                "/users/1/items", headers=auth, json=[{"itemType": "book", "title": "Parent"}]
            )
        ).json()["successful"]["0"]
        await client.post(
            "/users/1/items",
            headers=auth,
            json=[{"itemType": "note", "note": "<p>A thought</p>", "parentItem": parent["key"]}],
        )

        body = (
            await client.get(f"/web/libraries/{library_id}/items/{parent['key']}/children")
        ).json()

        assert body["total"] == 1
        assert body["items"][0]["data"]["note"] == "<p>A thought</p>"

    async def test_an_unknown_sort_field_is_refused(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """The parameter reaches a SQL ORDER BY, so it is checked against the
        same list the v3 API accepts rather than passed through."""
        library_id, _ = await self._seed(client, session)

        response = await client.get(f"/web/libraries/{library_id}/items?sort=nonsense")

        assert response.status_code == 400

    async def test_reading_a_file_needs_the_session(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        library_id, key = await self._seed(client, session)
        created = (
            await client.post(
                "/users/1/items",
                headers={"Zotero-API-Key": key},
                json=[{"itemType": "attachment", "linkMode": "imported_file", "title": "PDF"}],
            )
        ).json()["successful"]["0"]
        await client.post("/web/auth/logout", headers=csrf_headers(client))

        response = await client.get(f"/web/libraries/{library_id}/items/{created['key']}/file")

        assert response.status_code == 401


class TestFiles:
    """Attachment bytes reach the browser without an API key."""

    async def test_a_stored_file_is_served_to_the_session(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        from tests.test_files import CONTENT, authorization

        await register(client)
        key = (await admin.create_api_key(session, username="ada", name="seed")).key
        auth = {"Zotero-API-Key": key}
        library_id = (await client.get("/web/libraries")).json()[0]["id"]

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
        await client.post(authorized["url"], content=CONTENT)
        await client.post(
            f"/users/1/items/{created['key']}/file",
            headers=auth | {"If-None-Match": "*"},
            data={"upload": authorized["uploadKey"]},
        )

        response = await client.get(f"/web/libraries/{library_id}/items/{created['key']}/file")

        assert response.status_code == 200
        assert response.content == CONTENT
        assert response.headers["content-type"].startswith("text/plain")


class TestPlayingAFile:
    """Audio and video, which a browser fetches a second time to play.

    The file opens in a tab as a page the sandbox gives no origin, and the
    player in that page asks for the file again from there: a cross-site
    request, which the session cookie does not go with. So these are shown at
    an address of their own, which names one file for one browser session.
    """

    SOUND = b"RIFF\x24\x00\x00\x00WAVEfmt " + bytes(28)

    async def played(self, client: httpx2.AsyncClient) -> tuple[int, str]:
        from tests.test_web_files import upload

        await register(client)
        library_id = (await client.get("/web/libraries")).json()[0]["id"]
        response = await upload(
            client, library_id, self.SOUND, content_type="audio/wav", filename="tone.wav"
        )
        assert response.status_code == 201, response.text
        return library_id, response.json()["key"]

    async def test_it_is_shown_at_an_address_that_needs_no_cookie(
        self, client: httpx2.AsyncClient, app: Any
    ) -> None:
        library_id, item_key = await self.played(client)

        response = await client.get(f"/web/libraries/{library_id}/items/{item_key}/file")

        assert response.status_code == 303
        location = response.headers["location"]
        assert location.startswith("/web/")
        assert location.endswith(f"/{item_key}/file")
        # As the player asks for it: from a page with no origin, so no cookie.
        transport = httpx2.ASGITransport(app=app)
        async with httpx2.AsyncClient(transport=transport, base_url="http://testserver") as player:
            played = await player.get(location, headers={"Sec-Fetch-Dest": "audio"})
        assert played.status_code == 200
        assert played.content == self.SOUND
        assert played.headers["content-type"] == "audio/wav"
        assert "sandbox" in played.headers["content-security-policy"]

    async def test_a_download_and_other_files_are_answered_directly(
        self, client: httpx2.AsyncClient
    ) -> None:
        """Saved, or shown as what the tab itself holds, nothing asks again."""
        from tests.test_web_files import CONTENT, upload

        library_id, item_key = await self.played(client)
        paper = (await upload(client, library_id)).json()["key"]

        saved = await client.get(f"/web/libraries/{library_id}/items/{item_key}/file?download=1")
        shown = await client.get(f"/web/libraries/{library_id}/items/{paper}/file")

        assert saved.status_code == 200
        assert saved.content == self.SOUND
        assert shown.status_code == 200
        assert shown.content == CONTENT

    async def test_the_address_reaches_that_file_alone(self, client: httpx2.AsyncClient) -> None:
        from tests.test_web_files import upload

        library_id, item_key = await self.played(client)
        other = (
            await upload(client, library_id, self.SOUND, content_type="audio/wav", filename="b.wav")
        ).json()["key"]
        location = (await client.get(f"/web/libraries/{library_id}/items/{item_key}/file")).headers[
            "location"
        ]

        *start, expires, signature, _, _ = location.split("/")
        elsewhere = "/".join([*start, expires, signature, other, "file"])
        later = "/".join([*start, str(int(expires) + 3600), signature, item_key, "file"])
        forged = "/".join([*start, expires, signature[:-2] + "AA", item_key, "file"])
        garbled = "/".join([*start, expires, "%C3%A9", item_key, "file"])

        assert (await client.get(location)).status_code == 200
        for address in (elsewhere, later, forged, garbled):
            assert (await client.get(address)).status_code == 404

    async def test_the_address_ends_with_the_session(self, client: httpx2.AsyncClient) -> None:
        library_id, item_key = await self.played(client)
        location = (await client.get(f"/web/libraries/{library_id}/items/{item_key}/file")).headers[
            "location"
        ]

        await client.post("/web/auth/logout", headers=csrf_headers(client))

        assert (await client.get(location)).status_code == 404

    async def test_the_address_expires(self, client: httpx2.AsyncClient, monkeypatch: Any) -> None:
        from datetime import timedelta

        from altero.services import websessions

        library_id, item_key = await self.played(client)
        monkeypatch.setattr(websessions, "FILE_ADDRESS_LIFETIME", timedelta(seconds=-1))
        location = (await client.get(f"/web/libraries/{library_id}/items/{item_key}/file")).headers[
            "location"
        ]

        assert (await client.get(location)).status_code == 404

    async def test_the_library_is_asked_again(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """A member who has left the group since cannot go on playing its files."""
        from altero.models import Library, User
        from altero.services import groups
        from tests.test_web_files import group_with_ada, upload

        await register(client)
        group = await group_with_ada(session)
        item_key = (
            await upload(client, group.id, self.SOUND, content_type="audio/wav", filename="t.wav")
        ).json()["key"]
        location = (await client.get(f"/web/libraries/{group.id}/items/{item_key}/file")).headers[
            "location"
        ]
        assert (await client.get(location)).status_code == 200

        library = await session.get(Library, group.id)
        ada = await session.get(User, 1)
        assert library is not None
        assert ada is not None
        await groups.remove_member(session, library, ada)
        await session.commit()

        assert (await client.get(location)).status_code in (403, 404)


class TestTheCostOfTheLibraryList:
    async def test_every_group_is_asked_about_at_once(
        self, app: Any, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """What an account may do in each library is one statement, not one per group."""
        from tests.factories import make_group
        from tests.test_query_counts import capture_sql
        from tests.test_web_routes import register

        assert (await register(client)).status_code == 201
        for number in range(3):
            await make_group(session, group_id=200 + number, owner_id=1, name=f"Group {number}")

        with capture_sql(app) as statements:
            response = await client.get("/web/libraries")

        assert len(response.json()) == 4
        assert len([s for s in statements if "FROM groups" in s]) == 1, "\n\n".join(statements)


class TestDuplicatesArePagedNotRecomputed:
    async def test_a_second_page_reuses_the_first_pages_answer(
        self,
        client: httpx2.AsyncClient,
        session: AsyncSession,
        monkeypatch: Any,
    ) -> None:
        """The comparison reads the whole library; a write is what makes it stale."""
        from altero.services import admin, duplicates
        from tests.test_web_routes import register

        assert (await register(client)).status_code == 201
        library_id = int((await client.get("/web/libraries")).json()[0]["id"])
        key = (await admin.create_api_key(session, username="ada", name="seed")).key
        books = [{"itemType": "book", "title": "Moby-Dick", "date": "1851"} for _ in range(3)]
        await client.post("/users/1/items", headers={"Zotero-API-Key": key}, json=books)

        computed = 0
        find = duplicates._find

        async def counting(*args: Any) -> tuple[tuple[int, ...], ...]:
            nonlocal computed
            computed += 1
            return await find(*args)

        monkeypatch.setattr(duplicates, "_find", counting)
        listing = f"/web/libraries/{library_id}/items?scope=duplicates&limit=2"
        first = await client.get(listing)
        second = await client.get(listing + "&start=2")
        assert (len(first.json()["items"]), len(second.json()["items"]), computed) == (2, 1, 1)

        await client.post("/users/1/items", headers={"Zotero-API-Key": key}, json=books[:1])
        again = await client.get(f"/web/libraries/{library_id}/items?scope=duplicates")
        assert (len(again.json()["items"]), computed) == (4, 2)


class TestTheDisplayNames:
    async def test_base_field_mappings_come_from_the_schema(
        self, client: httpx2.AsyncClient
    ) -> None:
        response = await client.get("/web/schema")

        assert response.status_code == 200
        mappings = response.json()["mappings"]
        assert mappings["case"]["title"] == "caseName"
        assert mappings["email"]["title"] == "subject"
        assert mappings["statute"]["title"] == "nameOfAct"
        assert mappings["case"]["date"] == "dateDecided"
        german = (await client.get("/web/schema?locale=de")).json()
        assert german["mappings"] == mappings

    async def test_each_type_lists_its_fields_in_the_schema_s_order(
        self, client: httpx2.AsyncClient
    ) -> None:
        """What the Info pane draws, row by row, for an item of that type."""
        from altero.itemschema import get_schema

        types = (await client.get("/web/schema")).json()["types"]

        book = get_schema().get_item_type("book")
        assert types["book"]["fields"] == [field.name for field in book.fields]
        assert types["book"]["fields"][0] == "title"
        assert "note" not in types

    async def test_each_type_lists_its_creator_types_primary_first(
        self, client: httpx2.AsyncClient
    ) -> None:
        types = (await client.get("/web/schema")).json()["types"]

        assert types["book"]["creatorTypes"][0] == "author"
        assert types["film"]["creatorTypes"][0] == "director"
        assert "contributor" in types["film"]["creatorTypes"]

    async def test_cached_names_without_types_are_replaced(
        self, client: httpx2.AsyncClient
    ) -> None:
        from altero import __version__
        from altero.itemschema import get_schema

        previous = f'"{get_schema().version}-en-US-{__version__}-2"'
        response = await client.get("/web/schema", headers={"If-None-Match": previous})

        assert response.status_code == 200
        assert "types" in response.json()

    async def test_cached_names_without_mappings_are_replaced(
        self, client: httpx2.AsyncClient
    ) -> None:
        from altero import __version__
        from altero.itemschema import get_schema

        previous = f'"{get_schema().version}-en-US-{__version__}"'
        response = await client.get("/web/schema", headers={"If-None-Match": previous})

        assert response.status_code == 200
        assert response.json()["mappings"]["case"]["title"] == "caseName"

    async def test_a_browser_holding_them_is_told_they_have_not_changed(
        self, client: httpx2.AsyncClient
    ) -> None:
        """Asked for on every page load, and changed only by an upgrade."""
        first = await client.get("/web/schema?locale=de")
        again = await client.get(
            "/web/schema?locale=de", headers={"If-None-Match": first.headers["etag"]}
        )

        assert first.status_code == 200
        assert again.status_code == 304
        assert again.content == b""

    async def test_another_language_is_another_answer(self, client: httpx2.AsyncClient) -> None:
        german = await client.get("/web/schema?locale=de")
        french = await client.get(
            "/web/schema?locale=fr", headers={"If-None-Match": german.headers["etag"]}
        )

        assert french.status_code == 200
        assert french.headers["etag"] != german.headers["etag"]
