"""What a credential that gave up notes or file access may read.

``notes_read`` and ``files_read`` have been on an API key since the first
migration, and an OAuth token says the same two things as ``notes.read`` and
``files.read``. They were stored, reported on ``/keys/current``, listed on the
consent screen -- and enforced nowhere, so a token asking only for
``library.read`` read every note in the library and downloaded every file in
it. These are the negative tests that were missing.

The shape is upstream's. A note is *hidden* rather than redacted: 404 by key,
absent from every listing, and uncounted in ``numChildren``
(``Zotero_Permissions::canAccessObject`` and the ``itemTypeID != 1`` clause in
``Zotero_Items::search``). Files answer 403
(``ItemsController::_handleFileRequest``).
"""

import hashlib
from pathlib import Path

import httpx2
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from altero.models import Item, Library, LibraryType
from altero.services import storage
from altero.services.auth import get_library
from altero.settings import Settings
from tests.factories import make_api_key, make_item, make_user, tag_item

#: A key that gave up both permissions, and one that kept them.
NARROW = "R3strict3dK3yNoNot3sNoFil"
FULL = "P9NiFoyLeZu2bZNvvuQPDWsd"

WITHOUT = {"Zotero-API-Key": NARROW}
WITH = {"Zotero-API-Key": FULL}

CONTENT = b"Call me Ishmael."
MD5 = hashlib.md5(CONTENT, usedforsecurity=False).hexdigest()

BOOK = "BQQK2345"
NOTE = "NQTE2345"
LOOSE = "LQSE2345"
ATTACHMENT = "ATTA2345"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.sqlite'}",
        storage_path=tmp_path / "storage",
    )


@pytest.fixture
async def library(session: AsyncSession) -> Library:
    """A library holding a book with a child note, a loose note and a file."""
    await make_user(session, user_id=1)
    await make_api_key(session, key=FULL, user_id=1, name="Everything")
    await make_api_key(
        session, key=NARROW, user_id=1, name="Narrow", notes_read=False, files_read=False
    )

    library = await get_library(session, LibraryType.USER, 1)
    book = await make_item(session, library, key=BOOK, item_type="book", fields={"title": "Moby"})
    await make_item(
        session,
        library,
        key=NOTE,
        item_type="note",
        parent=book,
        fields={"note": "<p>confidential</p>"},
    )
    await make_item(
        session, library, key=LOOSE, item_type="note", fields={"note": "<p>also secret</p>"}
    )
    await make_item(session, library, key=ATTACHMENT, item_type="attachment", parent=book)

    library.version = 10
    await session.commit()
    return library


async def upload(client: httpx2.AsyncClient) -> None:
    """Put bytes on the attachment, with the key that may."""
    authorized = await client.post(
        f"/users/1/items/{ATTACHMENT}/file",
        headers=WITH | {"If-None-Match": "*"},
        data={
            "md5": MD5,
            "filename": "moby.txt",
            "filesize": str(len(CONTENT)),
            "mtime": "1700000000000",
            "contentType": "text/plain",
            "charset": "utf-8",
        },
    )
    body = authorized.json()
    await client.post(body["url"], content=CONTENT)
    await client.post(
        f"/users/1/items/{ATTACHMENT}/file",
        headers=WITH | {"If-None-Match": "*"},
        data={"upload": body["uploadKey"]},
    )


def keys_in(response: httpx2.Response) -> set[str]:
    return {entry["key"] for entry in response.json()}


class TestANoteIsHiddenWithoutNotesAccess:
    """Hidden, not redacted: upstream never serves an emptied note."""

    async def test_a_note_by_key_is_not_found(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        response = await client.get(f"/users/1/items/{NOTE}", headers=WITHOUT)

        assert response.status_code == 404
        assert "confidential" not in response.text

    async def test_no_note_appears_in_the_item_listing(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        response = await client.get("/users/1/items", headers=WITHOUT)

        assert keys_in(response) == {BOOK, ATTACHMENT}

    async def test_no_note_appears_among_top_level_items(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        response = await client.get("/users/1/items/top", headers=WITHOUT)

        assert keys_in(response) == {BOOK}

    async def test_no_note_appears_among_a_parent_s_children(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        response = await client.get(f"/users/1/items/{BOOK}/children", headers=WITHOUT)

        assert keys_in(response) == {ATTACHMENT}

    async def test_no_note_appears_in_the_trash(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await client.patch(
            f"/users/1/items/{LOOSE}",
            headers=WITH | {"If-Unmodified-Since-Version": "1"},
            json={"deleted": 1},
        )

        assert keys_in(await client.get("/users/1/items/trash", headers=WITH)) == {LOOSE}
        response = await client.get("/users/1/items/trash", headers=WITHOUT)

        assert keys_in(response) == set()

    async def test_a_note_is_absent_from_format_keys_and_versions(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        keys = await client.get("/users/1/items?format=keys", headers=WITHOUT)
        versions = await client.get("/users/1/items?format=versions", headers=WITHOUT)

        assert set(keys.text.split()) == {BOOK, ATTACHMENT}
        assert set(versions.json()) == {BOOK, ATTACHMENT}

    async def test_a_note_is_absent_from_an_atom_feed(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        response = await client.get("/users/1/items?format=atom", headers=WITHOUT)

        assert "confidential" not in response.text
        assert NOTE not in response.text

    async def test_num_children_does_not_count_the_hidden_note(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        """Otherwise the count is the one thing left saying a note is there."""
        narrow = await client.get(f"/users/1/items/{BOOK}", headers=WITHOUT)
        full = await client.get(f"/users/1/items/{BOOK}", headers=WITH)

        assert narrow.json()["meta"]["numChildren"] == 1
        assert full.json()["meta"]["numChildren"] == 2

    async def test_a_note_is_absent_from_a_collection_s_items(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        made = await client.post(
            "/users/1/collections",
            headers=WITH | {"If-Unmodified-Since-Version": "10"},
            json=[{"name": "Reading"}],
        )
        collection = made.json()["successful"]["0"]["key"]
        await client.patch(
            f"/users/1/items/{LOOSE}",
            headers=WITH | {"If-Unmodified-Since-Version": "1"},
            json={"collections": [collection]},
        )

        within = f"/users/1/collections/{collection}/items"
        assert keys_in(await client.get(within, headers=WITH)) == {LOOSE}
        response = await client.get(within, headers=WITHOUT)

        assert keys_in(response) == set()

    async def test_a_tag_carried_only_by_a_note_is_not_listed_within_items(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        await client.patch(
            f"/users/1/items/{LOOSE}",
            headers=WITH | {"If-Unmodified-Since-Version": "1"},
            json={"tags": [{"tag": "private"}]},
        )

        full = await client.get("/users/1/items/top/tags", headers=WITH)
        scoped = await client.get("/users/1/items/top/tags", headers=WITHOUT)

        assert "private" in [entry["tag"] for entry in full.json()]
        assert "private" not in [entry["tag"] for entry in scoped.json()]

    async def test_the_library_s_tags_and_a_collection_s_count_still_include_it(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        """As upstream counts them: neither ``Zotero_Tags::search`` nor
        ``Zotero_Collection::numItems`` asks the key about notes. Documented
        in docs/compatibility.md; a change here is a deliberate departure."""
        await client.patch(
            f"/users/1/items/{LOOSE}",
            headers=WITH | {"If-Unmodified-Since-Version": "1"},
            json={"tags": [{"tag": "private"}]},
        )
        made = await client.post(
            "/users/1/collections",
            headers=WITH | {"If-Unmodified-Since-Version": "11"},
            json=[{"name": "Reading"}],
        )
        collection = made.json()["successful"]["0"]["key"]
        await client.patch(
            f"/users/1/items/{LOOSE}",
            headers=WITH | {"If-Unmodified-Since-Version": "11"},
            json={"collections": [collection]},
        )

        listed = (await client.get("/users/1/tags", headers=WITHOUT)).json()
        single = await client.get("/users/1/tags/private", headers=WITHOUT)
        counted = await client.get(f"/users/1/collections/{collection}", headers=WITHOUT)

        assert [entry["meta"]["numItems"] for entry in listed if entry["tag"] == "private"] == [1]
        assert single.status_code == 200
        assert counted.json()["meta"]["numItems"] == 1

    async def test_a_note_s_own_tags_are_not_found(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        await client.patch(
            f"/users/1/items/{LOOSE}",
            headers=WITH | {"If-Unmodified-Since-Version": "1"},
            json={"tags": [{"tag": "private"}]},
        )

        response = await client.get(f"/users/1/items/{LOOSE}/tags", headers=WITHOUT)

        assert response.status_code == 404
        assert "private" not in response.text

    async def test_a_full_key_still_sees_every_note(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        """The teeth: every assertion above is about the narrow key alone."""
        listing = await client.get("/users/1/items", headers=WITH)
        single = await client.get(f"/users/1/items/{NOTE}", headers=WITH)

        assert keys_in(listing) == {BOOK, NOTE, LOOSE, ATTACHMENT}
        assert single.json()["data"]["note"] == "<p>confidential</p>"


IMAGE = "IMAG2345"
IMAGE_BYTES = b"\x89PNG\r\n\x1a\n a picture pasted into a private note"
FILES_ONLY = "F1lesButNoNot3sK3yF1les0"


class TestWhatIsEmbeddedInAHiddenNoteIsHiddenToo:
    """An image pasted into a note is its child and part of its content.

    Upstream withholds only the notes, so their images stayed listed under the
    hidden note's key, and a key with file access could download them.
    """

    @pytest.fixture
    async def image(self, session: AsyncSession, library: Library, settings: Settings) -> None:
        note = await session.scalar(select(Item).where(Item.key == NOTE))
        assert note is not None
        digest = hashlib.md5(IMAGE_BYTES, usedforsecurity=False).hexdigest()
        storage.store_file(settings.storage_path, digest, IMAGE_BYTES)
        await make_item(
            session,
            library,
            key=IMAGE,
            item_type="attachment",
            parent=note,
            fields={
                "linkMode": "embedded_image",
                "contentType": "image/png",
                "md5": digest,
                "mtime": "1",
            },
        )
        await make_api_key(session, key=FILES_ONLY, user_id=1, name="Files", notes_read=False)

    async def test_it_is_not_listed(self, client: httpx2.AsyncClient, image: None) -> None:
        for path in ("/users/1/items", "/users/1/items?format=keys", "/users/1/items?since=0"):
            response = await client.get(path, headers=WITHOUT)
            assert IMAGE not in response.text, path
            assert NOTE not in response.text, path

    async def test_it_is_not_found_by_key_and_its_file_is_not_served(
        self, client: httpx2.AsyncClient, image: None
    ) -> None:
        headers = {"Zotero-API-Key": FILES_ONLY}

        assert (await client.get(f"/users/1/items/{IMAGE}", headers=headers)).status_code == 404
        assert (await client.get(f"/users/1/items?itemKey={IMAGE}", headers=headers)).json() == []
        for route in ("file", "file/view"):
            response = await client.get(f"/users/1/items/{IMAGE}/{route}", headers=headers)
            assert response.status_code == 404, route

    async def test_it_cannot_be_written_or_deleted(
        self, client: httpx2.AsyncClient, image: None
    ) -> None:
        written = await client.post(
            "/users/1/items",
            headers=WITHOUT | {"Content-Type": "application/json"},
            json=[{"key": IMAGE, "version": 0, "title": "Mine now"}],
        )
        deleted = await client.delete(
            f"/users/1/items/{IMAGE}", headers=WITHOUT | {"If-Unmodified-Since-Version": "10"}
        )

        assert written.json()["failed"]["0"]["code"] == 404
        assert deleted.status_code == 404

    async def test_its_bytes_are_not_handed_out_as_already_uploaded(
        self, client: httpx2.AsyncClient, session: AsyncSession, image: None
    ) -> None:
        held = await session.scalar(select(Item).where(Item.key == IMAGE))
        assert held is not None
        held.registered_md5 = held.field_values()["md5"]
        await session.commit()

        response = await client.post(
            f"/users/1/items/{ATTACHMENT}/file",
            headers={"Zotero-API-Key": FILES_ONLY, "If-None-Match": "*"},
            data={
                "md5": held.registered_md5,
                "filename": "image.png",
                "filesize": str(len(IMAGE_BYTES)),
                "mtime": "1",
            },
        )

        assert response.status_code == 200
        assert "exists" not in response.json()

    async def test_a_full_key_still_sees_it(self, client: httpx2.AsyncClient, image: None) -> None:
        response = await client.get(f"/users/1/items/{IMAGE}", headers=WITH)

        assert response.status_code == 200
        assert response.json()["data"]["parentItem"] == NOTE


class TestAHiddenNoteCannotBeWritten:
    """A note withheld from a key is not there for it on the way in either.

    Reading one by key was a 404, while writing it went through: a batch
    naming its key changed it and answered with its whole text, and a single
    PATCH, PUT or DELETE changed or removed it.
    """

    HIDDEN = "HDNN2345"

    @pytest.fixture(autouse=True)
    async def hidden(self, session: AsyncSession, library: Library) -> None:
        await make_item(
            session, library, key=self.HIDDEN, item_type="note", fields={"note": "<p>private</p>"}
        )
        await session.commit()

    async def stored(self, client: httpx2.AsyncClient) -> str:
        response = await client.get(f"/users/1/items/{self.HIDDEN}", headers=WITH)
        return str(response.json()["data"]["note"])

    async def test_a_batch_naming_it_does_not_reach_it(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        response = await client.post(
            "/users/1/items",
            headers=WITHOUT,
            json=[{"key": self.HIDDEN, "version": 1, "tags": [{"tag": "found"}]}],
        )

        assert response.json()["failed"]["0"]["code"] == 404
        assert "private" not in response.text
        assert await self.stored(client) == "<p>private</p>"

    @pytest.mark.parametrize("method", ["PATCH", "PUT"])
    async def test_it_cannot_be_rewritten(
        self, client: httpx2.AsyncClient, library: Library, method: str
    ) -> None:
        response = await client.request(
            method,
            f"/users/1/items/{self.HIDDEN}",
            headers=WITHOUT | {"If-Unmodified-Since-Version": "1"},
            json={"itemType": "note", "note": "<p>overwritten</p>"},
        )

        assert response.status_code == 404
        assert await self.stored(client) == "<p>private</p>"

    @pytest.mark.parametrize(
        "path", [f"/users/1/items/{HIDDEN}", f"/users/1/items?itemKey={HIDDEN}"]
    )
    async def test_it_cannot_be_deleted(
        self, client: httpx2.AsyncClient, library: Library, path: str
    ) -> None:
        response = await client.delete(
            path, headers=WITHOUT | {"If-Unmodified-Since-Version": "10"}
        )

        assert response.status_code == 404
        assert await self.stored(client) == "<p>private</p>"

    async def test_a_tag_rename_does_not_reach_it(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """Renaming rewrites every item carrying the tag, the hidden note too."""
        note = await session.scalar(select(Item).where(Item.key == NOTE))
        book = await session.scalar(select(Item).where(Item.key == BOOK))
        assert note is not None
        assert book is not None
        for item in (note, book):
            await tag_item(session, library, item, "shared")
        await session.commit()

        refused = await client.patch(
            "/users/1/tags/shared",
            headers=WITHOUT | {"If-Unmodified-Since-Version": "10"},
            json={"tag": "renamed"},
        )

        assert refused.status_code == 403
        tags = (await client.get(f"/users/1/items/{NOTE}/tags", headers=WITH)).json()
        assert [entry["tag"] for entry in tags] == ["shared"]

    async def test_deleting_a_tag_leaves_it_on_a_hidden_note(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        for key in (NOTE, BOOK):
            item = await session.scalar(select(Item).where(Item.key == key))
            assert item is not None
            await tag_item(session, library, item, "shared")
        await session.commit()

        async def delete(version: str) -> httpx2.Response:
            return await client.delete(
                "/users/1/tags?tag=shared",
                headers=WITHOUT | {"If-Unmodified-Since-Version": version},
            )

        first = await delete("10")
        version = first.headers["Last-Modified-Version"]
        # Nothing it can see carries the tag now, so this one changes nothing.
        second = await delete(version)

        assert (first.status_code, second.status_code) == (204, 204)
        assert second.headers["Last-Modified-Version"] == version
        book = (await client.get(f"/users/1/items/{BOOK}", headers=WITH)).json()
        note = (await client.get(f"/users/1/items/{NOTE}", headers=WITH)).json()
        assert book["data"]["tags"] == []
        assert book["version"] == int(version)
        assert note["data"]["tags"] == [{"tag": "shared"}]
        assert note["version"] < int(version)
        deleted = (await client.get("/users/1/deleted?since=0", headers=WITH)).json()
        assert deleted["tags"] == []

    async def test_a_new_note_can_still_be_written(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        """As upstream allows; it is the key's own text it is sent back."""
        response = await client.post(
            "/users/1/items", headers=WITHOUT, json=[{"itemType": "note", "note": "<p>mine</p>"}]
        )

        assert response.json()["failed"] == {}


class TestFileBytesNeedFileAccess:
    async def test_the_redirect_is_refused(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        await upload(client)

        response = await client.get(f"/users/1/items/{ATTACHMENT}/file", headers=WITHOUT)

        assert response.status_code == 403

    async def test_the_bytes_are_refused(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        await upload(client)

        response = await client.get(f"/users/1/items/{ATTACHMENT}/file/content", headers=WITHOUT)

        assert response.status_code == 403
        assert CONTENT not in response.content

    async def test_the_view_route_is_refused(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        await upload(client)

        response = await client.get(f"/users/1/items/{ATTACHMENT}/file/view", headers=WITHOUT)

        assert response.status_code == 403

    async def test_the_attachment_itself_is_still_readable(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        """Only the bytes are withheld. The item describing them is not a file."""
        await upload(client)

        response = await client.get(f"/users/1/items/{ATTACHMENT}", headers=WITHOUT)

        assert response.status_code == 200
        assert response.json()["data"]["md5"] == MD5

    async def test_a_full_key_still_downloads(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        await upload(client)

        response = await client.get(
            f"/users/1/items/{ATTACHMENT}/file", headers=WITH, follow_redirects=True
        )

        assert response.status_code == 200
        assert response.content == CONTENT
