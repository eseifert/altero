"""Item properties of the wrong type, read as upstream reads them.

A tag ``type`` that is not a number was a 500 for the whole batch, and
``"deleted": "false"`` trashed the item, being a non-empty string. A file's
``mtime`` was kept as whatever text arrived and served as a header, so one with a
line break in it stopped the file from being served at all; upstream casts it
to an integer.
"""

import hashlib
from pathlib import Path
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from altero.models import Library, LibraryType
from altero.services import storage
from altero.services.auth import get_library
from tests.factories import make_api_key, make_item, make_user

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


@pytest.mark.parametrize("tag_type", ["x", None, [], True])
async def test_a_tag_type_that_is_not_a_number_is_refused(
    client: httpx2.AsyncClient, library: Library, tag_type: Any
) -> None:
    body = await post(client, {"itemType": "book", "tags": [{"tag": "a", "type": tag_type}]})

    assert body["failed"]["0"]["code"] == 400
    assert body["failed"]["0"]["message"].startswith("Invalid tag type")


async def test_a_tag_type_given_as_text_is_still_a_number(
    client: httpx2.AsyncClient, library: Library
) -> None:
    body = await post(client, {"itemType": "book", "tags": [{"tag": "a", "type": "1"}]})

    assert body["successful"]["0"]["data"]["tags"] == [{"tag": "a", "type": 1}]


@pytest.mark.parametrize(
    ("tag", "message"),
    [
        ({"tag": "a", "colour": "red"}, "Invalid tag property 'colour'"),
        ({"tag": ["a"]}, "Invalid tag name"),
        ({"tag": None}, "Invalid tag name"),
        ({}, "Tag object is empty"),
        ("a", "Tag must be an object"),
    ],
)
async def test_a_tag_upstream_would_not_read_is_refused(
    client: httpx2.AsyncClient, library: Library, tag: Any, message: str
) -> None:
    """A list name was stored as its Python spelling, "['a']", and an unknown
    property was dropped without a word."""
    body = await post(client, {"itemType": "book", "tags": [tag]})

    assert body["failed"]["0"]["message"] == message


async def test_tag_names_are_trimmed_and_empty_ones_dropped(
    client: httpx2.AsyncClient, library: Library
) -> None:
    """As upstream's setTags, rather than refusing the whole item for an empty
    tag a client left behind."""
    body = await post(
        client,
        {
            "itemType": "book",
            "tags": [{"tag": "  padded  "}, {"tag": ""}, {"tag": " \t"}, {"type": 1}, {"tag": 5}],
        },
    )

    tags = body["successful"]["0"]["data"]["tags"]
    assert sorted(tag["tag"] for tag in tags) == ["5", "padded"]


@pytest.mark.parametrize(
    ("title", "message"),
    [
        (["a"], "Unexpected array for property 'title'"),
        ({"a": 1}, "Unexpected object for property 'title'"),
    ],
)
async def test_a_field_value_that_is_not_text_is_refused(
    client: httpx2.AsyncClient, library: Library, title: Any, message: str
) -> None:
    """It was stored as its Python spelling, "['a']"."""
    body = await post(client, {"itemType": "book", "title": title})

    assert body["failed"]["0"]["message"] == message


@pytest.mark.parametrize(("value", "stored"), [(5, "5"), (True, "1"), (False, "")])
async def test_a_scalar_field_value_is_text_as_php_writes_it(
    client: httpx2.AsyncClient, library: Library, value: Any, stored: str
) -> None:
    body = await post(client, {"itemType": "book", "title": value})

    assert body["successful"]["0"]["data"]["title"] == stored


@pytest.mark.parametrize(
    ("creator", "message"),
    [
        ({"creatorType": "author", "firstName": "Ada"}, "'lastName' creator field must be set"),
        (
            {"creatorType": "author", "name": "Ada", "firstName": "A", "lastName": "L"},
            "'firstName' and 'name' creator fields are mutually exclusive",
        ),
        ({"creatorType": "author", "name": "Ada", "role": "x"}, "Invalid creator property 'role'"),
        ({"name": "Ada"}, "creator object must contain 'creatorType'"),
        ({"creatorType": "nobody", "name": "Ada"}, "'nobody' is not a valid creator type"),
        ({"creatorType": ["author"], "name": "Ada"}, "'['author']' is not a valid creator type"),
        ({"creatorType": {"a": 1}, "name": "Ada"}, "'{'a': 1}' is not a valid creator type"),
    ],
)
async def test_a_creator_upstream_would_not_read_is_refused(
    client: httpx2.AsyncClient, library: Library, creator: dict, message: str
) -> None:
    """A creator mixing the two name forms kept whichever was looked at first,
    and unknown properties were dropped."""
    body = await post(client, {"itemType": "book", "creators": [creator]})

    assert body["failed"]["0"]["message"].startswith(message)


async def test_an_author_is_allowed_on_every_item_type(
    client: httpx2.AsyncClient, library: Library
) -> None:
    """Upstream allows `author` in all item types, and refuses other creator
    types an item type does not have."""
    allowed = await post(
        client, {"itemType": "artwork", "creators": [{"creatorType": "author", "name": "Ada"}]}
    )
    refused = await post(
        client, {"itemType": "artwork", "creators": [{"creatorType": "editor", "name": "Ada"}]}
    )

    assert allowed["successful"]["0"]["data"]["creators"][0]["creatorType"] == "author"
    assert refused["failed"]["0"]["message"] == (
        "'editor' is not a valid creator type for item type 'artwork'"
    )


@pytest.mark.parametrize(
    ("attachment", "message"),
    [
        (
            {"linkMode": "linked_url", "url": "https://example.org", "filename": "a.pdf"},
            "'filename' is valid only for imported and embedded-image attachments",
        ),
        (
            {"linkMode": "linked_file", "path": "/a.pdf", "md5": "0" * 32},
            "'md5' is valid only for imported and embedded-image attachments",
        ),
        ({"linkMode": "imported_file", "path": "/a.pdf"}, "'path' is valid only for linked file"),
    ],
)
async def test_a_file_property_its_link_mode_has_no_use_for_is_refused(
    client: httpx2.AsyncClient, library: Library, attachment: dict, message: str
) -> None:
    """Stored and served before, so a link claimed a file it could not have."""
    body = await post(client, {"itemType": "attachment", **attachment})

    assert body["failed"]["0"]["message"].startswith(message)


async def test_what_the_desktop_sends_for_each_link_mode_is_kept(
    client: httpx2.AsyncClient, library: Library
) -> None:
    body = await post(
        client, {"itemType": "attachment", "linkMode": "linked_file", "path": "/a.pdf"}
    )
    imported = await post(
        client,
        {"itemType": "attachment", "linkMode": "imported_url", "filename": "a.html", "md5": None},
    )

    assert body["successful"]["0"]["data"]["path"] == "/a.pdf"
    assert imported["successful"]["0"]["data"]["filename"] == "a.html"


@pytest.mark.parametrize(
    ("item", "message"),
    [
        ({"itemType": "book", "collections": ["bad"]}, "'bad' is not a valid collection key"),
        ({"itemType": "note", "parentItem": "bad"}, "'parentItem' must be a valid item key"),
    ],
)
async def test_a_malformed_key_is_the_request_s_fault(
    client: httpx2.AsyncClient, library: Library, item: dict, message: str
) -> None:
    """A 409 said the object was missing, inviting a retry once it arrives."""
    body = await post(client, item)

    assert body["failed"]["0"]["code"] == 400
    assert body["failed"]["0"]["message"].startswith(message)


@pytest.mark.parametrize(
    ("given", "served"),
    [
        ("2020-01-02", "2020-01-02"),
        ("2020-01-02 10:00:00", "2020-01-02T10:00:00Z"),
        ("2020-01-02T10:00:00Z", "2020-01-02T10:00:00Z"),
        ("2020-01-02T10:00:00+02:00", "2020-01-02T08:00:00Z"),
        ("", ""),
    ],
)
async def test_an_access_date_is_kept_in_utc(
    client: httpx2.AsyncClient, library: Library, given: str, served: str
) -> None:
    """As upstream stores a SQL time in UTC and serves it in ISO 8601."""
    body = await post(client, {"itemType": "book", "accessDate": given})

    assert body["successful"]["0"]["data"]["accessDate"] == served


async def test_current_timestamp_is_the_time_of_the_write(
    client: httpx2.AsyncClient, library: Library
) -> None:
    body = await post(client, {"itemType": "book", "accessDate": "CURRENT_TIMESTAMP"})

    served = body["successful"]["0"]["data"]["accessDate"]
    assert served.endswith("Z")
    assert served[:4].isdigit()


@pytest.mark.parametrize("name", ["dateAdded", "dateModified"])
async def test_a_timestamp_with_an_offset_is_moved_to_utc(
    client: httpx2.AsyncClient, library: Library, name: str
) -> None:
    body = await post(client, {"itemType": "book", name: "2014-02-05T01:30:00+02:00"})

    assert body["successful"]["0"]["data"][name] == "2014-02-04T23:30:00Z"


@pytest.mark.parametrize("given", ["yesterday", "2020-13-01", "2020-01-02T10:00"])
async def test_an_access_date_that_is_not_a_date_is_refused(
    client: httpx2.AsyncClient, library: Library, given: str
) -> None:
    body = await post(client, {"itemType": "book", "accessDate": given})

    assert body["failed"]["0"]["message"].startswith("'accessDate' must be in ISO 8601")


@pytest.mark.parametrize("last_read", ["1700000000", 1.5, True])
async def test_last_read_must_be_an_integer(
    client: httpx2.AsyncClient, library: Library, last_read: Any
) -> None:
    body = await post(
        client,
        {"itemType": "attachment", "linkMode": "imported_file", "lastRead": last_read},
    )

    assert body["failed"]["0"]["message"] == "'lastRead' must be a Unix timestamp integer"


async def test_last_read_is_kept_as_the_desktop_sends_it(
    client: httpx2.AsyncClient, library: Library
) -> None:
    body = await post(
        client,
        {"itemType": "attachment", "linkMode": "imported_file", "lastRead": 1700000000},
    )

    assert body["successful"]["0"]["data"]["lastRead"] == 1700000000


@pytest.mark.parametrize("cleared", [None, "", False])
async def test_last_read_is_cleared_by_null_as_by_an_empty_value(
    client: httpx2.AsyncClient, library: Library, cleared: Any
) -> None:
    """Upstream stores `null` for each; the desktop omits the property instead."""
    created = await post(
        client,
        {"itemType": "attachment", "linkMode": "imported_file", "lastRead": 1700000000},
    )
    stored = created["successful"]["0"]["data"]

    body = await post(client, {**stored, "lastRead": cleared})

    assert "lastRead" not in body["successful"]["0"]["data"]


@pytest.mark.parametrize(
    "filename",
    ["D:/Foo/Bar/test.pdf", "C:\\Users\\matth\\test.pdf", "\\\\server\\share\\test.pdf", "a/b.pdf"],
)
async def test_a_stored_file_name_cannot_hold_a_directory(
    client: httpx2.AsyncClient, library: Library, filename: str
) -> None:
    """A path leaked by a plugin, which upstream refuses."""
    body = await post(
        client, {"itemType": "attachment", "linkMode": "imported_file", "filename": filename}
    )

    assert body["failed"]["0"]["message"] == (
        f"Stored-file filename '{filename}' cannot contain a directory path"
    )


async def test_nor_can_the_name_of_an_uploaded_file(
    client: httpx2.AsyncClient, session: AsyncSession, library: Library
) -> None:
    """The upload names the file too, and every member's desktop refused the
    item it was given."""
    await make_item(session, library, key="FILE2345", item_type="attachment", version=0)

    response = await client.post(
        "/users/1/items/FILE2345/file",
        headers={"Zotero-API-Key": KEY, "If-None-Match": "*"},
        data={"md5": "a" * 32, "filename": "../../evil.desktop", "filesize": "1", "mtime": "1"},
    )

    assert response.status_code == 400
    assert "cannot contain a directory path" in response.text


async def test_a_directory_already_stored_keeps_syncing(
    client: httpx2.AsyncClient, session: AsyncSession, library: Library
) -> None:
    await make_item(
        session,
        library,
        key="PATH2345",
        item_type="attachment",
        fields={"linkMode": "imported_file", "filename": "a/b.pdf"},
    )

    body = await post(
        client,
        {"key": "PATH2345", "version": 1, "filename": "a/b.pdf", "title": "Renamed"},
    )

    assert body["successful"]["0"]["data"]["title"] == "Renamed"


@pytest.mark.parametrize("filename", ["Sutton - 2.4 \\AA resolution.pdf", "foo\\bar.pdf"])
async def test_a_backslash_alone_is_part_of_a_name(
    client: httpx2.AsyncClient, library: Library, filename: str
) -> None:
    body = await post(
        client, {"itemType": "attachment", "linkMode": "imported_file", "filename": filename}
    )

    assert body["successful"]["0"]["data"]["filename"] == filename


@pytest.mark.parametrize("deleted", ["false", "0", 2, None])
async def test_deleted_must_be_a_boolean(
    client: httpx2.AsyncClient, library: Library, deleted: Any
) -> None:
    body = await post(client, {"itemType": "book", "deleted": deleted})

    assert body["failed"]["0"]["message"] == "'deleted' must be a boolean"


@pytest.mark.parametrize(
    ("deleted", "trashed"), [(True, True), (1, True), (False, False), (0, False)]
)
async def test_a_boolean_or_zero_or_one_is_taken(
    client: httpx2.AsyncClient, library: Library, deleted: Any, trashed: bool
) -> None:
    body = await post(client, {"itemType": "book", "deleted": deleted})

    assert bool(body["successful"]["0"]["data"].get("deleted")) is trashed


@pytest.mark.parametrize(
    ("mtime", "stored"),
    [
        (1700000000000, 1700000000000),
        ("1700000000000", 1700000000000),
        ("1\r\nX: y", 1),
        ("x", 0),
        # As PHP 8.4 casts them: past its integers, (int) stops at the largest;
        # past any double, the string reads as infinity, which casts to 0.
        # Python refused to read more than 4,300 digits at all.
        ("9" * 20, 2**63 - 1),
        ("9" * 5000, 0),
    ],
)
async def test_an_mtime_is_stored_as_an_integer(
    client: httpx2.AsyncClient, library: Library, mtime: Any, stored: int
) -> None:
    body = await post(
        client,
        {"itemType": "attachment", "linkMode": "imported_file", "mtime": mtime},
    )

    assert body["successful"]["0"]["data"]["mtime"] == stored


async def test_a_stored_mtime_that_is_not_a_number_does_not_break_the_download(
    client: httpx2.AsyncClient, session: AsyncSession, library: Library, app: FastAPI
) -> None:
    """One written before this check: the redirect still goes out."""
    content = b"the paper"
    digest = hashlib.md5(content, usedforsecurity=False).hexdigest()
    await make_item(
        session,
        library,
        key="FILE2345",
        item_type="attachment",
        fields={"linkMode": "imported_file", "md5": digest, "mtime": "1\r\nX-Injected: 1"},
    )
    await session.commit()
    path = storage.file_path(Path(app.state.settings.storage_path), digest)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)

    response = await client.get("/users/1/items/FILE2345/file", headers=JSON)

    assert response.status_code == 302
    assert response.headers["Zotero-File-Modification-Time"] == "0"


def test_last_read_is_refused_in_a_group_library() -> None:
    """It would tell every member when one of them last read something."""
    from altero.errors import InvalidInputError
    from altero.services.itemwrites import validate_item

    with pytest.raises(InvalidInputError, match="valid only for user library items"):
        validate_item(
            {"itemType": "attachment", "linkMode": "imported_file", "lastRead": 1},
            None,
            LibraryType.GROUP,
        )
