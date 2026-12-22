"""What may be the parent of what.

Upstream's rules, which the desktop client applies to itself before it uploads
(`Zotero.Item.prototype._saveData`): only notes, attachments and annotations
are children; a note or attachment hangs off a regular item, except an
embedded image, which may hang off a note; an annotation hangs off a file
attachment of a kind its reader opens -- a highlight, underline or note on a
PDF, an EPUB or an HTML snapshot, anything else on a PDF alone.

They are asked when an item is created or moved, not when one is re-sent
unchanged: an item a laxer server once stored under the wrong parent keeps
syncing rather than failing on every edit.
"""

from typing import Any

import httpx2
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from altero.models import CollectionItem, Item, Library, LibraryType
from altero.services.auth import get_library
from tests.factories import make_api_key, make_item, make_user

KEY = "P9NiFoyLeZu2bZNvvuQPDWsd"
JSON = {"Zotero-API-Key": KEY, "Content-Type": "application/json"}

PDF = "application/pdf"
EPUB = "application/epub+zip"
HTML = "text/html"


@pytest.fixture
async def library(session: AsyncSession) -> Library:
    await make_user(session, user_id=1)
    await make_api_key(session, key=KEY, user_id=1)
    library = await get_library(session, LibraryType.USER, 1)
    library.version = 10
    await session.commit()
    return library


async def post(client: httpx2.AsyncClient, *objects: dict[str, Any]) -> dict[str, Any]:
    response = await client.post("/users/1/items", headers=JSON, json=list(objects))
    assert response.status_code == 200, response.text
    return dict(response.json())


async def made(client: httpx2.AsyncClient, item: dict[str, Any]) -> str:
    """Create ``item`` and return its key, failing the test if it was refused."""
    body = await post(client, item)
    assert body["failed"] == {}, body["failed"]
    return str(body["successful"]["0"]["key"])


async def book(client: httpx2.AsyncClient) -> str:
    return await made(client, {"itemType": "book", "title": "Parent"})


async def file(
    client: httpx2.AsyncClient,
    parent: str | None = None,
    content_type: str = PDF,
    link_mode: str = "imported_file",
) -> str:
    attachment: dict[str, Any] = {
        "itemType": "attachment",
        "linkMode": link_mode,
        "contentType": content_type,
    }
    if parent:
        attachment["parentItem"] = parent
    return await made(client, attachment)


def annotation(parent: str | None, annotation_type: str = "highlight") -> dict[str, Any]:
    payload: dict[str, Any] = {
        "itemType": "annotation",
        "annotationType": annotation_type,
        "annotationColor": "#ffd400",
        "annotationSortIndex": "00001|000000|00000",
        "annotationPosition": '{"pageIndex":0,"rects":[[0,0,1,1]]}',
    }
    if annotation_type in ("highlight", "underline"):
        payload["annotationText"] = "a passage"
    if parent:
        payload["parentItem"] = parent
    return payload


def failure(body: dict[str, Any]) -> dict[str, Any]:
    assert body["successful"] == {}, body["successful"]
    return dict(body["failed"]["0"])


class TestChildCollections:
    @pytest.mark.parametrize("item_type", ["attachment", "note"])
    @pytest.mark.parametrize("extra", [{}, {"tags": [{"tag": "paper"}]}, {"collections": []}])
    async def test_becoming_a_child_removes_standalone_collection_memberships(
        self,
        client: httpx2.AsyncClient,
        session: AsyncSession,
        library: Library,
        item_type: str,
        extra: dict[str, Any],
    ) -> None:
        response = await client.post(
            "/users/1/collections",
            headers=JSON,
            json=[{"name": "Papers"}, {"name": "Reading"}],
        )
        collections = [entry["key"] for entry in response.json()["successful"].values()]
        parent = await made(client, {"itemType": "book", "collections": collections[:1]})
        data: dict[str, Any] = {"itemType": item_type, "collections": collections}
        if item_type == "attachment":
            data.update(linkMode="imported_file", contentType=PDF)
        child = await made(client, data)
        before = (await client.get(f"/users/1/items/{child}", headers=JSON)).json()

        result = await post(
            client,
            {
                "key": child,
                "version": before["version"],
                "parentItem": parent,
                **extra,
            },
        )

        assert result["failed"] == {}
        written = result["successful"]["0"]
        assert written["data"]["parentItem"] == parent
        assert written["data"]["collections"] == []
        downloaded = (
            await client.get(
                "/users/1/items",
                headers=JSON,
                params={"since": before["version"]},
            )
        ).json()
        assert [entry["key"] for entry in downloaded] == [child]
        assert downloaded[0]["data"]["collections"] == []
        assert not await session.scalar(
            select(CollectionItem.item_id)
            .join(Item, Item.id == CollectionItem.item_id)
            .where(Item.key == child)
        )
        parent_data = (await client.get(f"/users/1/items/{parent}", headers=JSON)).json()["data"]
        assert parent_data["collections"] == collections[:1]
        # Re-uploading the same parent must settle rather than keep rewriting.
        again = await post(
            client, {"key": child, "version": written["version"], "parentItem": parent}
        )
        assert again["unchanged"] == {"0": child}

    @pytest.mark.parametrize("existing", [False, True])
    @pytest.mark.parametrize("item_type", ["attachment", "note"])
    @pytest.mark.parametrize("collection_exists", [False, True])
    async def test_explicit_parent_and_nonempty_collections_are_refused(
        self,
        client: httpx2.AsyncClient,
        library: Library,
        existing: bool,
        item_type: str,
        collection_exists: bool,
    ) -> None:
        parent = await book(client)
        if collection_exists:
            response = await client.post(
                "/users/1/collections",
                headers=JSON,
                json=[{"key": "AAAA2345", "version": 0, "name": "Papers"}],
            )
            assert response.json()["failed"] == {}
        data: dict[str, Any] = {"itemType": item_type, "parentItem": parent}
        if item_type == "attachment":
            data["linkMode"] = "imported_file"
        if existing:
            key = await made(client, data)
            stored = (await client.get(f"/users/1/items/{key}", headers=JSON)).json()
            data = {"key": key, "version": stored["version"], "parentItem": parent}
        data["collections"] = ["AAAA2345"]

        refused = failure(await post(client, data))

        assert refused["code"] == 400
        assert refused["message"] == "Child items cannot be assigned to collections"


class TestWhatMayHaveAParent:
    async def test_an_item_cannot_be_its_own_parent(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        body = await post(
            client, {"key": "AAAA2345", "version": 0, "itemType": "note", "parentItem": "AAAA2345"}
        )

        refused = failure(body)
        assert refused["code"] == 400
        assert refused["message"].startswith("Item AAAA2345 cannot be a child of itself")

    async def test_a_regular_item_cannot_have_a_parent(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        """Upstream fails this with a 500; it is the client's mistake, so 400."""
        parent = await book(client)

        refused = failure(await post(client, {"itemType": "book", "parentItem": parent}))

        assert refused["code"] == 400

    async def test_saying_a_regular_item_has_no_parent_is_fine(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        await made(client, {"itemType": "book", "parentItem": False})

    async def test_a_note_made_into_a_book_leaves_its_parent(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        """Under a parent it would be in no top-level listing, and the parent
        could be made its child in turn."""
        parent = await book(client)
        note = await made(client, {"itemType": "note", "note": "n", "parentItem": parent})
        version = (await client.get(f"/users/1/items/{note}", headers=JSON)).json()["version"]

        body = await post(
            client, {"key": note, "version": version, "itemType": "book", "title": "Now a book"}
        )

        assert body["failed"] == {}
        assert "parentItem" not in body["successful"]["0"]["data"]
        top = await client.get("/users/1/items/top?format=keys", headers=JSON)
        assert set(top.text.split()) == {parent, note}


async def test_items_that_are_each_others_parent_can_be_deleted(
    client: httpx2.AsyncClient, session: AsyncSession, library: Library
) -> None:
    """Such a loop could be written by an earlier version; it kept the trash
    of its library from being emptied."""
    one = await make_item(session, library, key="AAAA2345", item_type="book")
    two = await make_item(session, library, key="BBBB2345", item_type="note", parent=one)
    one.parent_id = two.id
    await session.commit()

    response = await client.delete(
        "/users/1/items?itemKey=AAAA2345", headers=JSON | {"If-Unmodified-Since-Version": "10"}
    )

    assert response.status_code == 204, response.text
    deleted = (await client.get("/users/1/deleted?since=10", headers=JSON)).json()
    assert sorted(deleted["items"]) == ["AAAA2345", "BBBB2345"]


class TestNotes:
    async def test_a_note_goes_under_a_regular_item(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        await made(client, {"itemType": "note", "parentItem": await book(client), "note": "x"})

    async def test_a_note_cannot_go_under_a_note(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        parent = await made(client, {"itemType": "note", "note": "standalone"})

        refused = failure(await post(client, {"itemType": "note", "parentItem": parent}))

        # Upstream's shape, `data` included: the same 409 the desktop reads for
        # a missing parent, which here finds the parent present and stops.
        assert refused == {
            "code": 409,
            "message": "Parent item cannot be a note or attachment",
            "data": {"parentItem": parent},
        }

    async def test_a_note_cannot_go_under_an_attachment(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        parent = await file(client)

        refused = failure(await post(client, {"itemType": "note", "parentItem": parent}))

        assert refused["code"] == 409

    async def test_a_note_cannot_be_moved_under_a_note(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        note = await made(client, {"itemType": "note", "note": "moving"})
        other = await made(client, {"itemType": "note", "note": "standalone"})

        refused = failure(await post(client, {"key": note, "version": 11, "parentItem": other}))

        assert refused["code"] == 409


class TestAttachments:
    async def test_an_attachment_goes_under_a_regular_item(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        await file(client, await book(client))

    async def test_an_attachment_cannot_go_under_a_child_attachment(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        child = await file(client, await book(client))

        refused = failure(
            await post(
                client,
                {"itemType": "attachment", "linkMode": "imported_file", "parentItem": child},
            )
        )

        assert refused["code"] == 400
        assert refused["message"] == f"Parent item {child} cannot be a child attachment"

    async def test_a_file_cannot_go_under_a_note(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        note = await made(client, {"itemType": "note", "note": "standalone"})

        refused = failure(
            await post(
                client,
                {"itemType": "attachment", "linkMode": "imported_file", "parentItem": note},
            )
        )

        assert refused["code"] == 409

    async def test_an_embedded_image_goes_under_a_note(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        """How an image pasted into a note is stored."""
        note = await made(client, {"itemType": "note", "note": "<p><img/></p>"})

        await file(client, note, content_type="image/png", link_mode="embedded_image")

    async def test_an_embedded_image_goes_under_a_child_note(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        note = await made(
            client, {"itemType": "note", "parentItem": await book(client), "note": "<p/>"}
        )

        await file(client, note, content_type="image/png", link_mode="embedded_image")


class TestEmbeddedImages:
    """Upstream's ``item.test.js`` embedded-image cases."""

    async def test_one_must_have_a_parent(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        refused = failure(
            await post(
                client,
                {
                    "itemType": "attachment",
                    "linkMode": "embedded_image",
                    "contentType": "image/png",
                },
            )
        )

        assert refused["code"] == 400
        assert refused["message"] == "Embedded-image attachment must have a parent item"

    async def test_one_must_be_an_image(self, client: httpx2.AsyncClient, library: Library) -> None:
        note = await made(client, {"itemType": "note", "note": "<p/>"})
        refused = failure(
            await post(
                client,
                {
                    "itemType": "attachment",
                    "linkMode": "embedded_image",
                    "parentItem": note,
                    "contentType": "application/pdf",
                },
            )
        )

        assert refused["code"] == 400
        assert refused["message"] == "Embedded-image attachment must have an image content type"

    @pytest.mark.parametrize("moved_to", ["other note", False])
    async def test_its_parent_cannot_change(
        self, client: httpx2.AsyncClient, library: Library, moved_to: str | bool
    ) -> None:
        note = await made(client, {"itemType": "note", "note": "<p/>"})
        other = await made(client, {"itemType": "note", "note": "<p>2</p>"})
        image = await file(client, note, content_type="image/png", link_mode="embedded_image")

        version = (await client.get(f"/users/1/items/{image}", headers=JSON)).json()["version"]

        response = await client.patch(
            f"/users/1/items/{image}",
            headers=JSON,
            json={"version": version, "parentItem": other if moved_to else False},
        )

        assert response.status_code == 400
        assert response.text == "Cannot change parent item of embedded-image attachment"


class TestAnnotations:
    async def test_an_annotation_must_have_a_parent(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        refused = failure(await post(client, annotation(None)))

        assert refused["code"] == 400
        assert refused["message"] == "Annotation item must have a parent item"

    async def test_an_annotation_cannot_go_under_a_regular_item(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        refused = failure(await post(client, annotation(await book(client))))

        assert refused["code"] == 400
        assert "must be a file attachment" in refused["message"]

    async def test_an_annotation_cannot_go_under_a_link(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        link = await made(
            client,
            {"itemType": "attachment", "linkMode": "linked_url", "url": "https://example.org/"},
        )

        refused = failure(await post(client, annotation(link)))

        assert refused["code"] == 400

    @pytest.mark.parametrize("annotation_type", ["highlight", "underline", "note"])
    @pytest.mark.parametrize("content_type", [PDF, EPUB, HTML])
    async def test_a_text_annotation_goes_on_any_file_a_reader_opens(
        self, client: httpx2.AsyncClient, library: Library, annotation_type: str, content_type: str
    ) -> None:
        parent = await file(client, await book(client), content_type=content_type)
        # Each reader writes a sort index of its own shape, and upstream holds
        # an annotation to its parent's.
        sort_index = {EPUB: "00001|00000000", HTML: "0000001"}.get(
            content_type, "00001|000000|00000"
        )

        await made(
            client, annotation(parent, annotation_type) | {"annotationSortIndex": sort_index}
        )

    @pytest.mark.parametrize("annotation_type", ["image", "ink", "text"])
    async def test_a_drawn_annotation_goes_on_a_pdf(
        self, client: httpx2.AsyncClient, library: Library, annotation_type: str
    ) -> None:
        parent = await file(client, await book(client), content_type=PDF)

        await made(client, annotation(parent, annotation_type))

    @pytest.mark.parametrize("annotation_type", ["image", "ink", "text"])
    @pytest.mark.parametrize("content_type", [EPUB, HTML])
    async def test_a_drawn_annotation_goes_on_a_pdf_alone(
        self, client: httpx2.AsyncClient, library: Library, annotation_type: str, content_type: str
    ) -> None:
        parent = await file(client, await book(client), content_type=content_type)

        refused = failure(await post(client, annotation(parent, annotation_type)))

        assert refused["code"] == 400
        assert "must be a PDF" in refused["message"]

    async def test_a_highlight_cannot_go_on_a_plain_text_file(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        parent = await file(client, await book(client), content_type="text/plain")

        refused = failure(await post(client, annotation(parent)))

        assert refused["code"] == 400
        assert refused["message"].endswith("must be a PDF, EPUB, or HTML attachment")

    async def test_an_annotation_moved_to_an_epub_is_checked_too(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        parent = await book(client)
        pdf = await file(client, parent, content_type=PDF)
        epub = await file(client, parent, content_type=EPUB)
        ink = await made(client, annotation(pdf, "ink"))

        refused = failure(await post(client, {"key": ink, "version": 14, "parentItem": epub}))

        assert refused["code"] == 400


class TestWhatIsAlreadyStored:
    async def test_an_item_re_sent_under_the_parent_it_has_is_not_refused(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """A graph a laxer server once accepted keeps syncing.

        A note under a note, stored before these rules: an edit that leaves the
        parent where it is goes through, as it would on zotero.org, which asks
        a note about its parent only when the note is created.
        """
        parent = await make_item(session, library, key="AAAA2345", item_type="note")
        await make_item(
            session, library, key="BBBB2345", item_type="note", parent=parent, version=10
        )
        await session.commit()

        body = await post(
            client,
            {"key": "BBBB2345", "version": 10, "parentItem": "AAAA2345", "note": "edited"},
        )

        assert body["failed"] == {}
