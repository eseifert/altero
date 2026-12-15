"""pyzotero, the Python client most scripts and tools use, against a live server.

pyzotero is a consumer, not a reference: where it relies on something zotero.org
does not do, the dataserver still decides what altero does. These checks show
that the calls people make with it work, over a real socket, because some of
its requests -- the file upload's -- cannot be routed through a test client.

pyzotero blocks, so each call runs in a thread while the server answers on the
event loop.
"""

import asyncio
import hashlib
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import httpx2
import pytest
from pyzotero import zotero
from sqlalchemy.ext.asyncio import AsyncSession
from tests.factories import make_api_key, make_group, make_user

from compatibility_tests.helpers import KEY

CONTENT = b"%PDF-1.4\nCall me Ishmael. Some years ago, never mind how long precisely...\n"


async def run[T](call: Callable[[], T]) -> T:
    return await asyncio.to_thread(call)


@pytest.fixture(params=["user", "group"])
async def zot(
    request: pytest.FixtureRequest, session: AsyncSession, socket_client: httpx2.AsyncClient
) -> AsyncIterator[zotero.Zotero]:
    await make_user(session)
    await make_api_key(session, all_groups_read=True, all_groups_write=True)
    if request.param == "group":
        await make_group(session)
    library = zotero.Zotero(1 if request.param == "user" else 100, request.param, KEY)
    library.endpoint = str(socket_client.base_url)
    yield library
    if library.client:
        library.client.close()


def book(title: str, **fields: Any) -> dict[str, Any]:
    return {
        "itemType": "book",
        "title": title,
        "creators": [{"creatorType": "author", "firstName": "Herman", "lastName": "Melville"}],
        **fields,
    }


async def create(zot: zotero.Zotero, *items: dict[str, Any]) -> list[dict[str, Any]]:
    created = await run(lambda: zot.create_items(list(items)))
    assert created["failed"] == {}
    return [created["successful"][str(index)] for index in range(len(items))]


def write(path: Path, content: bytes) -> str:
    path.write_bytes(content)
    return str(path)


async def test_an_item_is_created_read_updated_and_deleted(zot: zotero.Zotero) -> None:
    (created,) = await create(zot, book("Moby-Dick", date="1851"))
    key = created["key"]
    after_create = await run(zot.last_modified_version)

    item = await run(lambda: zot.item(key))
    assert item["data"]["title"] == "Moby-Dick"
    assert item["meta"]["creatorSummary"] == "Melville"
    item["data"]["title"] = "Moby-Dick; or, The Whale"
    await run(lambda: zot.update_item(item["data"]))

    updated = await run(lambda: zot.item(key))
    assert updated["data"]["title"] == "Moby-Dick; or, The Whale"
    assert updated["version"] > after_create
    assert await run(lambda: zot.item_versions(since=after_create)) == {key: updated["version"]}

    await run(lambda: zot.delete_item(updated))
    deleted = await run(lambda: zot.deleted(since=updated["version"]))
    assert deleted["items"] == [key]
    assert await run(zot.num_items) == 0


async def test_everything_follows_the_pages(zot: zotero.Zotero) -> None:
    await create(zot, *(book(f"Volume {number}") for number in range(7)))

    first = await run(lambda: zot.items(limit=3))
    assert len(first) == 3
    everything = await run(lambda: zot.everything(zot.items(limit=3)))
    assert sorted(item["data"]["title"] for item in everything) == [
        f"Volume {number}" for number in range(7)
    ]
    assert await run(zot.num_items) == 7


async def test_an_item_is_filed_in_a_subcollection_and_taken_out(zot: zotero.Zotero) -> None:
    parent = (await run(lambda: zot.create_collections([{"name": "Whaling"}])))["successful"]["0"]
    child = (
        await run(
            lambda: zot.create_collections([{"name": "Ships", "parentCollection": parent["key"]}])
        )
    )["successful"]["0"]
    (item,) = await create(zot, book("Moby-Dick"))

    await run(lambda: zot.addto_collection(child["key"], item))
    assert [entry["key"] for entry in await run(lambda: zot.collection_items(child["key"]))] == [
        item["key"]
    ]
    assert await run(lambda: zot.num_collectionitems(child["key"])) == 1
    subcollections = await run(lambda: zot.collections_sub(parent["key"]))
    assert [entry["data"]["name"] for entry in subcollections] == ["Ships"]
    every = await run(zot.all_collections)
    assert sorted(entry["data"]["name"] for entry in every) == ["Ships", "Whaling"]

    filed = await run(lambda: zot.item(item["key"]))
    await run(lambda: zot.deletefrom_collection(child["key"], filed))
    assert await run(lambda: zot.collection_items(child["key"])) == []

    await run(lambda: zot.delete_collection(zot.collection(child["key"])))
    remaining = await run(zot.collections)
    assert [entry["data"]["name"] for entry in remaining] == ["Whaling"]


async def test_tags_are_added_listed_and_deleted(zot: zotero.Zotero) -> None:
    (item,) = await create(zot, book("Moby-Dick"))

    await run(lambda: zot.add_tags(zot.item(item["key"]), "whales", "sea"))
    assert sorted(await run(lambda: zot.item_tags(item["key"]))) == ["sea", "whales"]
    assert sorted(await run(zot.tags)) == ["sea", "whales"]

    await run(lambda: zot.delete_tags("sea"))
    assert await run(zot.tags) == ["whales"]
    assert await run(lambda: zot.item_tags(item["key"])) == ["whales"]


async def test_an_attachment_is_uploaded_and_downloaded(zot: zotero.Zotero, tmp_path: Path) -> None:
    """pyzotero failed before sending a byte when `params` held no `key` (#81)."""
    (parent,) = await create(zot, book("Moby-Dick"))
    path = write(tmp_path / "moby.pdf", CONTENT)

    result = await run(lambda: zot.attachment_simple([path], parent["key"]))

    assert result["failure"] == []
    assert len(result["success"]) == 1
    key = result["success"][0]["key"]
    attachment = await run(lambda: zot.item(key))
    assert attachment["data"]["md5"] == hashlib.md5(CONTENT, usedforsecurity=False).hexdigest()
    assert attachment["data"]["filename"] == "moby.pdf"
    assert attachment["data"]["parentItem"] == parent["key"]
    assert await run(lambda: zot.file(key)) == CONTENT
    (tmp_path / "downloaded").mkdir()
    await run(lambda: zot.dump(key, path=tmp_path / "downloaded"))
    assert (tmp_path / "downloaded" / "moby.pdf").read_bytes() == CONTENT


async def test_an_attachment_s_file_is_replaced(zot: zotero.Zotero, tmp_path: Path) -> None:
    path = write(tmp_path / "moby.pdf", CONTENT)
    (uploaded,) = (await run(lambda: zot.attachment_simple([path])))["success"]
    previous = hashlib.md5(CONTENT, usedforsecurity=False).hexdigest()

    replacement = CONTENT + b"It is a way I have of driving off the spleen.\n"
    write(tmp_path / "moby.pdf", replacement)
    # With the md5 of the file it replaces, pyzotero sends `If-Match` rather
    # than `If-None-Match: *`.
    payload = [{"key": uploaded["key"], "filename": path, "md5": previous}]
    result = await run(lambda: zot.upload_attachments(payload))

    assert [entry["key"] for entry in result["success"]] == [uploaded["key"]]
    assert await run(lambda: zot.file(uploaded["key"])) == replacement


async def test_bytes_the_server_holds_are_not_sent_again(
    zot: zotero.Zotero, tmp_path: Path
) -> None:
    first = write(tmp_path / "moby.pdf", CONTENT)
    second = write(tmp_path / "copy.pdf", CONTENT)
    await run(lambda: zot.attachment_simple([first]))

    result = await run(lambda: zot.attachment_simple([second]))

    assert result["success"] == []
    assert len(result["unchanged"]) == 1
    assert await run(lambda: zot.file(result["unchanged"][0]["key"])) == CONTENT


async def test_full_text_is_set_and_read_back(zot: zotero.Zotero, tmp_path: Path) -> None:
    path = write(tmp_path / "moby.pdf", CONTENT)
    (attachment,) = (await run(lambda: zot.attachment_simple([path])))["success"]
    key = attachment["key"]
    before = await run(zot.last_modified_version)

    text = {"content": "Call me Ishmael.", "indexedPages": 1, "totalPages": 1}
    await run(lambda: zot.set_fulltext(key, text))

    assert await run(lambda: zot.fulltext_item(key)) == text
    assert list(await run(lambda: zot.new_fulltext(since=before))) == [key]


async def test_a_saved_search_is_created_and_deleted(zot: zotero.Zotero) -> None:
    conditions = [{"condition": "title", "operator": "contains", "value": "whale"}]

    created = await run(lambda: zot.saved_search("Whales", conditions))

    key = created["successful"]["0"]["key"]
    searches = await run(zot.searches)
    assert [(search["data"]["name"], search["data"]["conditions"]) for search in searches] == [
        ("Whales", conditions)
    ]
    assert await run(lambda: zot.delete_saved_search([key])) == 204
    assert await run(zot.searches) == []


async def test_items_are_exported_and_cited(zot: zotero.Zotero) -> None:
    await create(zot, book("Moby-Dick", date="1851", publisher="Harper & Brothers"))

    exported = await run(lambda: zot.items(format="bibtex"))
    # Capitals protected with braces, as BibTeX.js protects them.
    assert [(entry["ENTRYTYPE"], entry["title"]) for entry in exported.entries] == [
        ("book", "Moby-{Dick}")
    ]
    (entry,) = await run(lambda: zot.items(content="bib", style="apa"))
    assert "Melville" in entry
    assert "Moby-Dick" in entry


async def test_the_key_and_its_groups_are_described(
    session: AsyncSession, socket_client: httpx2.AsyncClient
) -> None:
    await make_user(session)
    await make_api_key(session, all_groups_read=True, all_groups_write=True)
    await make_group(session)
    library = zotero.Zotero(1, "user", KEY)
    library.endpoint = str(socket_client.base_url)

    described = await run(library.key_info)
    groups = await run(library.groups)

    assert described["userID"] == 1
    assert described["access"]["user"]["files"] is True
    assert [group["id"] for group in groups] == [100]
