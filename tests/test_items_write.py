"""Writing items."""

import time
from typing import Any

import httpx2
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from altero.models import Library, LibraryType
from altero.services import itemwrites
from altero.services.auth import get_library
from tests.factories import (
    index_fulltext,
    make_api_key,
    make_collection,
    make_item,
    make_user,
    tag_item,
)

KEY = "P9NiFoyLeZu2bZNvvuQPDWsd"
AUTH = {"Zotero-API-Key": KEY}
JSON = AUTH | {"Content-Type": "application/json"}


@pytest.fixture
async def library(session: AsyncSession) -> Library:
    await make_user(session, user_id=1)
    await make_api_key(session, key=KEY, user_id=1)
    library = await get_library(session, LibraryType.USER, 1)
    library.version = 10
    await session.commit()
    return library


class TestCreate:
    @pytest.mark.parametrize("kind", ["items", "collections", "searches"])
    @pytest.mark.parametrize("complete", [False, True])
    async def test_a_missing_versioned_object_is_not_recreated(
        self, client: httpx2.AsyncClient, library: Library, kind: str, complete: bool
    ) -> None:
        data = {
            "items": {"itemType": "book", "title": "Former item"},
            "collections": {"name": "Former collection"},
            "searches": {
                "name": "Former search",
                "conditions": [{"condition": "title", "operator": "contains", "value": "Former"}],
            },
        }
        payload = {"key": "MISSING2", "version": 5}
        if complete:
            payload.update(data[kind])
        response = await client.post(f"/users/1/{kind}", headers=JSON, json=[payload])
        assert response.status_code == 200
        body = response.json()
        assert body["successful"] == {}
        assert body["failed"]["0"]["code"] == 404
        assert response.headers["Last-Modified-Version"] == "10"
        assert (await client.get(f"/users/1/{kind}/MISSING2", headers=AUTH)).status_code == 404

    @pytest.mark.parametrize("kind", ["items", "collections", "searches"])
    async def test_a_recreated_object_leaves_the_deletion_log(
        self, client: httpx2.AsyncClient, library: Library, kind: str
    ) -> None:
        # A client that last synced before the deletion fetches the object and
        # then applies `/deleted`; were the key still listed, it would erase the
        # copy it had just downloaded and never see it again.
        data = {
            "items": {"itemType": "book", "title": "Returning"},
            "collections": {"name": "Returning"},
            "searches": {
                "name": "Returning",
                "conditions": [{"condition": "title", "operator": "contains", "value": "R"}],
            },
        }[kind]
        created = await client.post(
            f"/users/1/{kind}", headers=JSON, json=[{"key": "BACK2345", "version": 0, **data}]
        )
        assert created.json()["successful"]["0"]["key"] == "BACK2345"
        parameter = {"items": "itemKey", "collections": "collectionKey", "searches": "searchKey"}
        deleted = await client.delete(
            f"/users/1/{kind}?{parameter[kind]}=BACK2345",
            headers=AUTH
            | {"If-Unmodified-Since-Version": created.headers["Last-Modified-Version"]},
        )
        assert deleted.status_code == 204
        log = (await client.get("/users/1/deleted?since=0", headers=AUTH)).json()
        assert log[kind] == ["BACK2345"]

        # A recreation that fails leaves the record where it was.
        refused = await client.post(
            f"/users/1/{kind}",
            headers=JSON,
            json=[{"key": "BACK2345", "version": 0, **data, "unknownProperty": 1}],
        )
        assert refused.json()["failed"]["0"]["code"] == 400
        log = (await client.get("/users/1/deleted?since=0", headers=AUTH)).json()
        assert log[kind] == ["BACK2345"]

        recreated = await client.post(
            f"/users/1/{kind}", headers=JSON, json=[{"key": "BACK2345", "version": 0, **data}]
        )
        assert recreated.json()["successful"]["0"]["key"] == "BACK2345"
        log = (await client.get("/users/1/deleted?since=0", headers=AUTH)).json()
        assert log[kind] == []

    @pytest.mark.parametrize("kind", ["items", "collections"])
    async def test_a_relation_given_twice_is_stored_once(
        self, client: httpx2.AsyncClient, library: Library, kind: str
    ) -> None:
        related = "http://zotero.org/users/1/items/ABCD2345"
        data = {"items": {"itemType": "book"}, "collections": {"name": "Related"}}[kind]
        response = await client.post(
            f"/users/1/{kind}",
            headers=JSON,
            json=[{**data, "relations": {"dc:relation": [related, related]}}],
        )

        assert response.status_code == 200, response.text
        stored = response.json()["successful"]["0"]["data"]["relations"]
        assert stored == {"dc:relation": related}

    async def test_an_item_is_created(self, client: httpx2.AsyncClient, library: Library) -> None:
        response = await client.post(
            "/users/1/items", headers=JSON, json=[{"itemType": "book", "title": "Moby-Dick"}]
        )

        assert response.status_code == 200
        body = response.json()
        assert list(body) == ["successful", "success", "unchanged", "failed"]
        assert body["failed"] == {}
        created = body["successful"]["0"]
        assert created["data"]["title"] == "Moby-Dick"
        assert created["version"] == 11

    async def test_the_deprecated_success_map_is_also_emitted(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        body = (
            await client.post("/users/1/items", headers=JSON, json=[{"itemType": "book"}])
        ).json()

        assert body["success"]["0"] == body["successful"]["0"]["key"]

    async def test_the_library_version_advances_once_per_request(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        response = await client.post(
            "/users/1/items",
            headers=JSON,
            json=[{"itemType": "book"}, {"itemType": "thesis"}],
        )

        assert response.headers["Last-Modified-Version"] == "11"
        assert {obj["version"] for obj in response.json()["successful"].values()} == {11}

    @pytest.mark.parametrize("kind", ["items", "collections", "searches", "fulltext"])
    async def test_a_single_object_must_still_be_in_an_array(
        self, client: httpx2.AsyncClient, library: Library, kind: str
    ) -> None:
        response = await client.post(
            f"/users/1/{kind}",
            headers=JSON | {"If-Unmodified-Since-Version": "10"},
            json={"itemType": "book"},
        )

        assert response.status_code == 400
        assert response.text == "Uploaded data must be a JSON array"

    @pytest.mark.parametrize(
        ("kind", "name"),
        [
            ("items", "item"),
            ("collections", "collection"),
            ("searches", "search"),
            ("fulltext", "full-text"),
        ],
    )
    async def test_an_entry_that_is_not_an_object_fails_alone(
        self, client: httpx2.AsyncClient, library: Library, kind: str, name: str
    ) -> None:
        """Upstream fails that entry in the report and saves the rest."""
        response = await client.post(
            f"/users/1/{kind}",
            headers=JSON | {"If-Unmodified-Since-Version": "10"},
            json=[{"itemType": "book"}, "book"],
        )

        assert response.status_code == 200
        assert response.json()["failed"]["1"] == {
            "code": 400,
            "message": f"Invalid value for index 1 in uploaded data; expected JSON {name} object",
        }

    async def test_a_client_supplied_key_is_kept(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        body = (
            await client.post(
                "/users/1/items",
                headers=JSON,
                json=[{"key": "AAAA2345", "version": 0, "itemType": "book"}],
            )
        ).json()

        assert body["successful"]["0"]["key"] == "AAAA2345"

    async def test_a_child_may_name_a_parent_from_the_same_request(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        response = await client.post(
            "/users/1/items",
            headers=JSON,
            json=[
                {"key": "AAAA2345", "version": 0, "itemType": "book"},
                {"itemType": "note", "note": "A note", "parentItem": "AAAA2345"},
            ],
        )

        assert response.json()["failed"] == {}
        child = response.json()["successful"]["1"]
        assert child["data"]["parentItem"] == "AAAA2345"

    async def test_creators_tags_and_collections_are_stored(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_collection(session, library, key="CQLL2345")

        body = (
            await client.post(
                "/users/1/items",
                headers=JSON,
                json=[
                    {
                        "itemType": "book",
                        "title": "Moby-Dick",
                        "creators": [
                            {
                                "creatorType": "author",
                                "firstName": "Herman",
                                "lastName": "Melville",
                            }
                        ],
                        "tags": [{"tag": "fiction"}, {"tag": "auto", "type": 1}],
                        "collections": ["CQLL2345"],
                    }
                ],
            )
        ).json()

        data = body["successful"]["0"]["data"]
        assert data["creators"][0]["lastName"] == "Melville"
        assert {t["tag"] for t in data["tags"]} == {"fiction", "auto"}
        assert data["collections"] == ["CQLL2345"]

    async def test_a_tag_named_twice_is_carried_once(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        """Upstream's `Zotero_Tag::addItem` skips an item the tag already has."""
        tags = [{"tag": "a"}, {"tag": "a"}, {"tag": "a", "type": 1}, {"tag": "a", "type": 1}]
        response = await client.post(
            "/users/1/items", headers=JSON, json=[{"itemType": "book", "tags": tags}]
        )

        assert response.status_code == 200
        assert response.json()["failed"] == {}
        stored = response.json()["successful"]["0"]["data"]["tags"]
        assert sorted((t["tag"], t.get("type", 0)) for t in stored) == [("a", 0), ("a", 1)]

    def test_many_tags_are_read_in_linear_time(self) -> None:
        """Each was looked for among all before it: 20,000 took twelve seconds,
        during which the server answered nobody."""
        tags = [{"tag": f"tag {number}"} for number in range(20_000)]
        started = time.process_time()

        assert len(itemwrites._validate_tags(tags)) == 20_000
        assert time.process_time() - started < 2

    async def test_a_deleted_tag_put_back_stops_being_deleted(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        item = await make_item(session, library, key="AAAA2345")
        await tag_item(session, library, item, "fiction")
        await tag_item(session, library, item, "poetry")
        await client.delete(
            "/users/1/tags?tag=fiction || poetry",
            headers=AUTH | {"If-Unmodified-Since-Version": "10"},
        )

        response = await client.post(
            "/users/1/items",
            headers=JSON,
            json=[{"itemType": "book", "tags": [{"tag": "fiction", "type": 1}, {"tag": "new"}]}],
        )

        assert response.json()["failed"] == {}
        body = (await client.get("/users/1/deleted?since=10", headers=AUTH)).json()
        assert body["tags"] == ["poetry"]

    async def test_a_single_field_creator_is_stored(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        body = (
            await client.post(
                "/users/1/items",
                headers=JSON,
                json=[
                    {
                        "itemType": "book",
                        "creators": [{"creatorType": "author", "name": "Some Institution"}],
                    }
                ],
            )
        ).json()

        assert body["successful"]["0"]["data"]["creators"] == [
            {"creatorType": "author", "name": "Some Institution"}
        ]

    async def test_the_template_s_nameless_creator_is_left_out(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        """`/items/new` seeds one empty creator, and posting it back stores none.

        Upstream: "On item creation, ignore single nameless creator, because
        that's in the item template that the API returns".
        """
        template = (await client.get("/items/new?itemType=book")).json()
        assert template["creators"] == [{"creatorType": "author", "firstName": "", "lastName": ""}]

        body = (await client.post("/users/1/items", headers=JSON, json=[template])).json()

        assert body["failed"] == {}
        assert body["successful"]["0"]["data"]["creators"] == []

    async def test_writing_requires_write_permission(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_user(session, user_id=2, username="reader")
        await make_api_key(session, key="READONLY", user_id=2, library_write=False)

        response = await client.post(
            "/users/2/items",
            headers={"Zotero-API-Key": "READONLY"},
            json=[{"itemType": "book"}],
        )

        assert response.status_code == 403


class TestCreateFailures:
    async def test_an_unknown_item_type_fails_that_object_only(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        response = await client.post(
            "/users/1/items",
            headers=JSON,
            json=[{"itemType": "book"}, {"itemType": "nosuch"}],
        )

        assert response.status_code == 200
        body = response.json()
        assert set(body["successful"]) == {"0"}
        assert body["failed"]["1"]["code"] == 400
        assert "nosuch" in body["failed"]["1"]["message"]

    async def test_a_field_invalid_for_the_type_is_rejected(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        body = (
            await client.post(
                "/users/1/items",
                headers=JSON,
                json=[{"itemType": "book", "caseName": "Nope"}],
            )
        ).json()

        assert body["failed"]["0"]["code"] == 400

    async def test_an_unknown_field_is_rejected(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        body = (
            await client.post(
                "/users/1/items", headers=JSON, json=[{"itemType": "book", "nope": "x"}]
            )
        ).json()

        assert body["failed"]["0"]["code"] == 400

    async def test_an_invalid_creator_type_is_rejected(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        body = (
            await client.post(
                "/users/1/items",
                headers=JSON,
                json=[
                    {
                        "itemType": "book",
                        "creators": [{"creatorType": "director", "lastName": "X"}],
                    }
                ],
            )
        ).json()

        assert body["failed"]["0"]["code"] == 400

    @pytest.mark.parametrize(
        "nameless",
        [
            {"creatorType": "author", "firstName": "", "lastName": ""},
            {"creatorType": "author", "name": "  "},
            {"creatorType": "author"},
        ],
    )
    async def test_a_nameless_creator_beside_another_is_rejected(
        self, client: httpx2.AsyncClient, library: Library, nameless: dict[str, str]
    ) -> None:
        """Only the template's single one is forgiven, and only on creation."""
        body = (
            await client.post(
                "/users/1/items",
                headers=JSON,
                json=[
                    {
                        "itemType": "book",
                        "creators": [nameless, {"creatorType": "author", "lastName": "X"}],
                    }
                ],
            )
        ).json()

        assert body["failed"]["0"]["code"] == 400
        assert body["failed"]["0"]["message"] == (
            "creator object must contain 'firstName'/'lastName' or 'name'"
        )

    @pytest.mark.parametrize("part", ["name", "firstName", "lastName"])
    async def test_a_creator_name_too_long_fails_that_object_only(
        self, client: httpx2.AsyncClient, library: Library, part: str
    ) -> None:
        """Issue #75: one long name made PostgreSQL fail the whole batch.

        Upstream refuses names over 255 characters with 413 and quotes the
        first 50 in ``data``, which the desktop shows beside the item.
        """
        names = ", ".join(f"Écrivain{index}, A." for index in range(30))
        assert len(names) > 255
        creator = {"creatorType": "author", part: names}
        if part != "name":
            creator |= {"firstName": "A", "lastName": "B", part: names}
        response = await client.post(
            "/users/1/items",
            headers=JSON,
            json=[
                {"itemType": "book", "title": "Fine"},
                {"itemType": "book", "creators": [creator]},
                {"itemType": "book", "creators": [{"creatorType": "author", "name": "x" * 255}]},
            ],
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert set(body["successful"]) == {"0", "2"}
        failure = body["failed"]["1"]
        assert failure["code"] == 413
        assert failure["data"] == {"field": "creator", "value": names[:50]}
        assert failure["message"].startswith(
            f"The creator name \N{LEFT SINGLE QUOTATION MARK}{names[:50]}\N{HORIZONTAL ELLIPSIS}"
        )

    async def test_a_tag_too_long_fails_that_object_only(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        """PostgreSQL refused the whole batch; upstream refuses the one item.

        ``data.tag`` carrying the whole name is what makes the desktop offer
        its long-tag fixer.
        """
        name = "Ä" * 256
        response = await client.post(
            "/users/1/items",
            headers=JSON,
            json=[
                {"itemType": "book", "tags": [{"tag": "fine"}]},
                {"itemType": "book", "tags": [{"tag": name}]},
                {"itemType": "book", "tags": [{"tag": "x" * 255}]},
            ],
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert set(body["successful"]) == {"0", "2"}
        failure = body["failed"]["1"]
        assert failure["code"] == 413
        assert failure["message"] == f"Tag '{name[:50]}\N{HORIZONTAL ELLIPSIS}' too long"
        assert failure["data"] == {"tag": name}

    async def test_a_nameless_creator_on_an_existing_item_is_rejected(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345", version=10)
        await session.commit()

        body = (
            await client.post(
                "/users/1/items",
                headers=JSON,
                json=[
                    {
                        "key": "AAAA2345",
                        "version": 10,
                        "creators": [{"creatorType": "author", "firstName": "", "lastName": ""}],
                    }
                ],
            )
        ).json()

        assert body["failed"]["0"]["code"] == 400

    async def test_a_missing_parent_names_itself(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        """409 with the key, which the desktop reads to upload the parent.

        `_checkObjectUploadError` marks the parent unsynced and queues it when
        `data.parentItem` names one it holds and has not queued.
        """
        body = (
            await client.post(
                "/users/1/items",
                headers=JSON,
                json=[{"itemType": "note", "parentItem": "ZZZZ2345", "note": "x"}],
            )
        ).json()

        assert body["failed"]["0"] == {
            "code": 409,
            "message": "Parent item ZZZZ2345 not found",
            "data": {"parentItem": "ZZZZ2345"},
        }

    async def test_a_missing_collection_names_itself(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        body = (
            await client.post(
                "/users/1/items",
                headers=JSON,
                json=[{"itemType": "book", "collections": ["ZZZZ2345"]}],
            )
        ).json()

        assert body["failed"]["0"] == {
            "code": 409,
            "message": "Collection ZZZZ2345 not found",
            "data": {"collection": "ZZZZ2345"},
        }

    async def test_a_single_write_with_a_missing_parent_is_a_conflict(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345", item_type="note", version=10)
        await session.commit()

        response = await client.patch(
            "/users/1/items/AAAA2345",
            headers=JSON | {"If-Unmodified-Since-Version": "10"},
            json={"parentItem": "ZZZZ2345"},
        )

        assert response.status_code == 409
        assert response.text == "Parent item ZZZZ2345 not found"

    async def test_a_failed_object_does_not_advance_the_version(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        response = await client.post("/users/1/items", headers=JSON, json=[{"itemType": "nosuch"}])

        assert response.headers["Last-Modified-Version"] == "10"

    async def test_more_than_fifty_objects_are_rejected(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        response = await client.post(
            "/users/1/items", headers=JSON, json=[{"itemType": "book"}] * 51
        )

        assert response.status_code == 413

    async def test_a_malformed_body_is_rejected(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        response = await client.post("/users/1/items", headers=JSON, json="nope")

        assert response.status_code == 400


class TestReplaceAndUpdate:
    async def test_put_replaces_the_whole_item(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(
            session,
            library,
            key="AAAA2345",
            version=10,
            fields={"title": "Old", "publisher": "Harper"},
        )

        response = await client.put(
            "/users/1/items/AAAA2345",
            headers=JSON,
            json={"itemType": "book", "title": "New", "version": 10},
        )

        assert response.status_code == 204
        body = (await client.get("/users/1/items/AAAA2345", headers=AUTH)).json()
        assert body["data"]["title"] == "New"
        assert "publisher" not in body["data"]

    async def test_patch_leaves_untouched_properties_alone(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(
            session,
            library,
            key="AAAA2345",
            version=10,
            fields={"title": "Old", "publisher": "Harper"},
        )

        response = await client.patch(
            "/users/1/items/AAAA2345",
            headers=JSON,
            json={"itemType": "book", "title": "New", "version": 10},
        )

        assert response.status_code == 204
        body = (await client.get("/users/1/items/AAAA2345", headers=AUTH)).json()
        assert body["data"]["title"] == "New"
        assert body["data"]["publisher"] == "Harper"

    async def test_the_version_header_may_carry_the_precondition(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345", version=10)

        response = await client.patch(
            "/users/1/items/AAAA2345",
            headers=JSON | {"If-Unmodified-Since-Version": "10"},
            json={"itemType": "book", "title": "New"},
        )

        assert response.status_code == 204

    async def test_a_stale_version_is_rejected(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345", version=10)

        response = await client.patch(
            "/users/1/items/AAAA2345",
            headers=JSON,
            json={"itemType": "book", "title": "New", "version": 3},
        )

        assert response.status_code == 412

    async def test_a_missing_version_is_rejected(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345", version=10)

        response = await client.patch(
            "/users/1/items/AAAA2345", headers=JSON, json={"itemType": "book"}
        )

        assert response.status_code == 428

    async def test_updating_advances_the_version(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345", version=10)

        response = await client.patch(
            "/users/1/items/AAAA2345",
            headers=JSON,
            json={"itemType": "book", "title": "New", "version": 10},
        )

        assert response.headers["Last-Modified-Version"] == "11"

    async def test_an_item_can_be_moved_to_the_trash(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345", version=10)

        await client.patch(
            "/users/1/items/AAAA2345",
            headers=JSON,
            json={"itemType": "book", "deleted": 1, "version": 10},
        )

        trash = (await client.get("/users/1/items/trash", headers=AUTH)).json()
        assert [i["key"] for i in trash] == ["AAAA2345"]


UNCHANGED_OBJECTS: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {
    "items": ({"itemType": "book", "title": "Same"}, {"title": "Same"}),
    "collections": ({"name": "Same"}, {"name": "Same"}),
    "searches": (
        {
            "name": "Same",
            "conditions": [{"condition": "title", "operator": "contains", "value": "S"}],
        },
        {"name": "Same"},
    ),
}


class TestAnUnchangedSingleWrite:
    """Re-sending an object as it is takes no version, as upstream's
    `ApiController::handleObjectWrite` answers with the original one."""

    @pytest.mark.parametrize("method", ["PUT", "PATCH"])
    @pytest.mark.parametrize("kind", ["items", "collections", "searches"])
    async def test_it_leaves_the_library_version_alone(
        self, client: httpx2.AsyncClient, library: Library, kind: str, method: str
    ) -> None:
        created, patch = UNCHANGED_OBJECTS[kind]
        posted = await client.post(
            f"/users/1/{kind}", headers=JSON, json=[{"key": "SAME2345", "version": 0, **created}]
        )
        version = posted.headers["Last-Modified-Version"]
        stored = (await client.get(f"/users/1/{kind}/SAME2345", headers=AUTH)).json()["data"]

        response = await client.request(
            method,
            f"/users/1/{kind}/SAME2345",
            headers=JSON | {"If-Unmodified-Since-Version": version},
            json=stored if method == "PUT" else patch,
        )

        assert response.status_code == 204
        assert response.headers["Last-Modified-Version"] == version
        after = (await client.get(f"/users/1/{kind}/SAME2345", headers=AUTH)).json()
        assert after["version"] == int(version)
        assert after["data"] == stored
        listing = await client.get(f"/users/1/{kind}?format=versions", headers=AUTH)
        assert listing.headers["Last-Modified-Version"] == version

    async def test_a_change_still_takes_one(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        posted = await client.post(
            "/users/1/items",
            headers=JSON,
            json=[{"key": "SAME2345", "version": 0, "itemType": "book"}],
        )
        version = int(posted.headers["Last-Modified-Version"])

        response = await client.patch(
            "/users/1/items/SAME2345",
            headers=JSON | {"If-Unmodified-Since-Version": str(version)},
            json={"title": "Different"},
        )

        assert response.headers["Last-Modified-Version"] == str(version + 1)


class TestThePatchLeavesTheTwoFlagsAlone:
    """``deleted`` and ``inPublications`` under a partial write.

    ``Zotero_Items::updateFromJSON`` sets each only when the object mentions it
    or the write replaces -- ``if (isset($json->deleted) || !$partialUpdate)``,
    and the same line again for ``inPublications``. Collections and searches
    already followed that rule here; items did not, so any patch that did not
    restate them cleared both. Filing an item from the browser untrashed it,
    and publishing one that was in the trash brought it back out.
    """

    async def test_a_patch_that_says_nothing_leaves_it_in_the_trash(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345", version=10, deleted=True)

        await client.patch(
            "/users/1/items/AAAA2345",
            headers=JSON,
            json={"itemType": "book", "title": "New", "version": 10},
        )

        body = (await client.get("/users/1/items/AAAA2345", headers=AUTH)).json()
        assert body["data"]["deleted"] == 1

    async def test_a_patch_that_says_nothing_leaves_it_published(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345", version=10, in_publications=True)

        await client.patch(
            "/users/1/items/AAAA2345",
            headers=JSON,
            json={"itemType": "book", "title": "New", "version": 10},
        )

        body = (await client.get("/users/1/items/AAAA2345", headers=AUTH)).json()
        assert body["data"]["inPublications"] is True

    async def test_a_patch_that_says_so_still_takes_it_out_of_the_trash(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """The client writes the flag out when it goes, rather than dropping it."""
        await make_item(session, library, key="AAAA2345", version=10, deleted=True)

        await client.patch(
            "/users/1/items/AAAA2345",
            headers=JSON,
            json={"itemType": "book", "deleted": False, "version": 10},
        )

        body = (await client.get("/users/1/items/AAAA2345", headers=AUTH)).json()
        assert "deleted" not in body["data"]

    async def test_a_replacing_put_still_clears_what_it_leaves_out(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(
            session, library, key="AAAA2345", version=10, deleted=True, in_publications=True
        )

        await client.put(
            "/users/1/items/AAAA2345",
            headers=JSON,
            json={"itemType": "book", "title": "New", "version": 10},
        )

        body = (await client.get("/users/1/items/AAAA2345", headers=AUTH)).json()
        assert "deleted" not in body["data"]
        assert "inPublications" not in body["data"]


class TestDelete:
    async def test_an_item_is_deleted(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345")

        response = await client.delete(
            "/users/1/items/AAAA2345",
            headers=AUTH | {"If-Unmodified-Since-Version": "10"},
        )

        assert response.status_code == 204
        assert (await client.get("/users/1/items/AAAA2345", headers=AUTH)).status_code == 404

    async def test_deleting_without_a_version_is_rejected(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345")

        response = await client.delete("/users/1/items/AAAA2345", headers=AUTH)

        assert response.status_code == 428
        assert response.text == "If-Unmodified-Since-Version must be provided for delete requests"

    async def test_deleting_with_a_stale_version_is_rejected(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345", version=5)

        response = await client.delete(
            "/users/1/items/AAAA2345",
            headers=AUTH | {"If-Unmodified-Since-Version": "3"},
        )

        assert response.status_code == 412
        assert response.text == (
            "Item has been modified since specified version (expected 3, found 5)"
        )

    async def test_the_item_s_own_version_is_what_is_compared(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """As upstream compares for one object: other changes to the library
        since the client read this item do not make its copy stale."""
        await make_item(session, library, key="AAAA2345", version=3)
        assert library.version > 3

        response = await client.delete(
            "/users/1/items/AAAA2345",
            headers=AUTH | {"If-Unmodified-Since-Version": "3"},
        )

        assert response.status_code == 204

    async def test_a_non_numeric_version_is_rejected(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345")

        response = await client.delete(
            "/users/1/items/AAAA2345", headers=AUTH | {"If-Unmodified-Since-Version": "x"}
        )

        assert response.status_code == 400

    async def test_deleting_an_unknown_item_is_a_404(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        response = await client.delete(
            "/users/1/items/ZZZZ2345", headers=AUTH | {"If-Unmodified-Since-Version": "10"}
        )

        assert response.status_code == 404

    async def test_several_items_are_deleted_by_key(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345")
        await make_item(session, library, key="BBBB2345")
        await make_item(session, library, key="CCCC2345")

        response = await client.delete(
            "/users/1/items?itemKey=AAAA2345,BBBB2345",
            headers=AUTH | {"If-Unmodified-Since-Version": "10"},
        )

        assert response.status_code == 204
        remaining = (await client.get("/users/1/items", headers=AUTH)).json()
        assert [i["key"] for i in remaining] == ["CCCC2345"]

    async def test_deleting_more_than_fifty_is_rejected(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        keys = ",".join(f"AAAA{n:04d}" for n in range(51))

        response = await client.delete(
            f"/users/1/items?itemKey={keys}",
            headers=AUTH | {"If-Unmodified-Since-Version": "10"},
        )

        assert response.status_code == 413

    async def test_deleting_a_parent_deletes_its_children(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        # A note whose parent is gone has nothing to attach to, and leaving it
        # behind would point at a row that no longer exists.
        parent = await make_item(session, library, key="AAAA2345")
        await make_item(session, library, key="BBBB2345", item_type="note", parent=parent)

        await client.delete(
            "/users/1/items/AAAA2345", headers=AUTH | {"If-Unmodified-Since-Version": "10"}
        )

        assert (await client.get("/users/1/items", headers=AUTH)).json() == []

    async def test_a_deleted_child_is_reported_in_the_delete_log(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        parent = await make_item(session, library, key="AAAA2345")
        await make_item(session, library, key="BBBB2345", item_type="note", parent=parent)

        await client.delete(
            "/users/1/items/AAAA2345", headers=AUTH | {"If-Unmodified-Since-Version": "10"}
        )

        body = (await client.get("/users/1/deleted?since=10", headers=AUTH)).json()
        assert sorted(body["items"]) == ["AAAA2345", "BBBB2345"]

    async def test_an_attachment_is_deleted_with_its_indexed_text(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        # The client indexes a PDF and uploads the text; deleting the
        # attachment has to take that text with it, or the row is left naming
        # an item that is gone.
        parent = await make_item(session, library, key="AAAA2345")
        child = await make_item(
            session, library, key="BBBB2345", item_type="attachment", parent=parent
        )
        await index_fulltext(session, library, child, "Call me Ishmael.")

        response = await client.delete(
            "/users/1/items?itemKey=BBBB2345,AAAA2345",
            headers=AUTH | {"If-Unmodified-Since-Version": "10"},
        )

        assert response.status_code == 204
        assert (await client.get("/users/1/items", headers=AUTH)).json() == []

    async def test_a_parent_is_deleted_with_its_indexed_attachment(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        # The same text, reached through the parent rather than named outright.
        parent = await make_item(session, library, key="AAAA2345")
        child = await make_item(
            session, library, key="BBBB2345", item_type="attachment", parent=parent
        )
        await index_fulltext(session, library, child, "Call me Ishmael.")

        response = await client.delete(
            "/users/1/items/AAAA2345", headers=AUTH | {"If-Unmodified-Since-Version": "10"}
        )

        assert response.status_code == 204
        assert (await client.get("/users/1/items", headers=AUTH)).json() == []

    async def test_a_tag_left_with_no_items_is_removed(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        from sqlalchemy import func, select

        from altero.models import Tag

        item = await make_item(session, library, key="AAAA2345")
        await tag_item(session, library, item, "fiction")

        await client.delete(
            "/users/1/items/AAAA2345", headers=AUTH | {"If-Unmodified-Since-Version": "10"}
        )

        # The tag is already invisible over the API, which joins through items,
        # but the row would otherwise accumulate.
        remaining = await session.scalar(select(func.count()).select_from(Tag))
        assert remaining == 0

    async def test_a_tag_still_used_elsewhere_is_kept(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        one = await make_item(session, library, key="AAAA2345")
        two = await make_item(session, library, key="BBBB2345")
        await tag_item(session, library, one, "fiction")
        await tag_item(session, library, two, "fiction")

        await client.delete(
            "/users/1/items/AAAA2345", headers=AUTH | {"If-Unmodified-Since-Version": "10"}
        )

        assert [t["tag"] for t in (await client.get("/users/1/tags", headers=AUTH)).json()] == [
            "fiction"
        ]

    async def test_deleting_an_item_removes_its_tag_links(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        item = await make_item(session, library, key="AAAA2345")
        await tag_item(session, library, item, "fiction")

        await client.delete(
            "/users/1/items/AAAA2345", headers=AUTH | {"If-Unmodified-Since-Version": "10"}
        )

        assert (await client.get("/users/1/tags", headers=AUTH)).json() == []


class TestWriteTokens:
    TOKEN = "a" * 32

    async def test_a_replayed_token_is_rejected(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        headers = JSON | {"Zotero-Write-Token": self.TOKEN}

        first = await client.post("/users/1/items", headers=headers, json=[{"itemType": "book"}])
        second = await client.post("/users/1/items", headers=headers, json=[{"itemType": "book"}])

        assert first.status_code == 200
        assert second.status_code == 412

    async def test_a_different_token_is_accepted(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        await client.post(
            "/users/1/items",
            headers=JSON | {"Zotero-Write-Token": self.TOKEN},
            json=[{"itemType": "book"}],
        )
        second = await client.post(
            "/users/1/items",
            headers=JSON | {"Zotero-Write-Token": "b" * 32},
            json=[{"itemType": "book"}],
        )

        assert second.status_code == 200

    async def test_a_malformed_token_is_rejected(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        response = await client.post(
            "/users/1/items",
            headers=JSON | {"Zotero-Write-Token": "short"},
            json=[{"itemType": "book"}],
        )

        assert response.status_code == 400


class TestUnlistedFields:
    """Attachments, notes and annotations carry data the schema does not list.

    Their field sets were taken from live responses; the published schema gives
    `attachment` only title, accessDate and url, and `note` and `annotation`
    nothing at all.
    """

    async def test_the_servers_own_attachment_template_round_trips(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        # Whatever /items/new offers must be acceptable back.
        for mode in ("imported_file", "imported_url", "linked_file", "linked_url"):
            template = (await client.get(f"/items/new?itemType=attachment&linkMode={mode}")).json()

            response = await client.post("/users/1/items", headers=JSON, json=[template])

            assert response.json()["failed"] == {}, mode

    async def test_attachment_storage_fields_are_stored(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        body = (
            await client.post(
                "/users/1/items",
                headers=JSON,
                json=[
                    {
                        "itemType": "attachment",
                        "linkMode": "imported_url",
                        "title": "Snapshot",
                        "url": "https://example.org/",
                        "contentType": "text/html",
                        "charset": "utf-8",
                        "filename": "page.html",
                        "md5": "0" * 32,
                        "mtime": "1700000000000",
                    }
                ],
            )
        ).json()

        assert body["failed"] == {}
        data = body["successful"]["0"]["data"]
        assert data["linkMode"] == "imported_url"
        assert data["contentType"] == "text/html"
        assert data["filename"] == "page.html"

    async def test_a_linked_file_keeps_its_path(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        body = (
            await client.post(
                "/users/1/items",
                headers=JSON,
                json=[
                    {
                        "itemType": "attachment",
                        "linkMode": "linked_file",
                        "title": "Local",
                        "path": "attachments:paper.pdf",
                    }
                ],
            )
        ).json()

        assert body["successful"]["0"]["data"]["path"] == "attachments:paper.pdf"

    async def test_an_annotation_keeps_its_fields(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        # A PDF: a highlight hangs off a file a reader opens, as upstream asks.
        parent = (
            await client.post(
                "/users/1/items",
                headers=JSON,
                json=[
                    {
                        "itemType": "attachment",
                        "linkMode": "imported_file",
                        "contentType": "application/pdf",
                    }
                ],
            )
        ).json()["successful"]["0"]["key"]

        body = (
            await client.post(
                "/users/1/items",
                headers=JSON,
                json=[
                    {
                        "itemType": "annotation",
                        "parentItem": parent,
                        "annotationType": "highlight",
                        "annotationText": "a passage",
                        "annotationColor": "#ffd400",
                        "annotationSortIndex": "00001|000000|00000",
                    }
                ],
            )
        ).json()

        assert body["failed"] == {}
        data = body["successful"]["0"]["data"]
        assert data["annotationType"] == "highlight"
        assert data["annotationText"] == "a passage"

    async def test_a_storage_field_is_still_rejected_for_a_book(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        body = (
            await client.post(
                "/users/1/items",
                headers=JSON,
                json=[{"itemType": "book", "linkMode": "imported_file"}],
            )
        ).json()

        assert body["failed"]["0"]["code"] == 400


class TestClientTimestamps:
    async def test_supplied_timestamps_round_trip(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        # A client uploading an existing library must not have its history
        # rewritten to the moment of upload.
        body = (
            await client.post(
                "/users/1/items",
                headers=JSON,
                json=[
                    {
                        "itemType": "book",
                        "title": "Old",
                        "dateAdded": "2019-01-01T10:00:00Z",
                        "dateModified": "2019-06-02T11:30:00Z",
                    }
                ],
            )
        ).json()

        data = body["successful"]["0"]["data"]
        assert data["dateAdded"] == "2019-01-01T10:00:00Z"
        assert data["dateModified"] == "2019-06-02T11:30:00Z"

    async def test_missing_timestamps_default_to_now(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        body = (
            await client.post("/users/1/items", headers=JSON, json=[{"itemType": "book"}])
        ).json()

        data = body["successful"]["0"]["data"]
        assert data["dateAdded"].startswith("20")
        assert data["dateAdded"].endswith("Z")

    async def test_a_malformed_timestamp_is_rejected(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        body = (
            await client.post(
                "/users/1/items",
                headers=JSON,
                json=[{"itemType": "book", "dateAdded": "not a date"}],
            )
        ).json()

        assert body["failed"]["0"]["code"] == 400

    async def test_date_added_survives_an_update(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        created = (
            await client.post(
                "/users/1/items",
                headers=JSON,
                json=[
                    {
                        "itemType": "book",
                        "title": "T",
                        "dateAdded": "2019-01-01T10:00:00Z",
                    }
                ],
            )
        ).json()["successful"]["0"]
        key, version = created["key"], created["version"]

        await client.patch(
            f"/users/1/items/{key}",
            headers=JSON,
            json={"itemType": "book", "title": "T2", "version": version},
        )

        body = (await client.get(f"/users/1/items/{key}", headers=AUTH)).json()
        assert body["data"]["dateAdded"] == "2019-01-01T10:00:00Z"


class TestPartialUploads:
    """The client uploads only what changed.

    Having synced an item once, it keeps the server's version in a local cache
    and later uploads a diff against it — `{key, version, ...changed fields}`
    with no `itemType`. Upstream treats such an object as a partial update and
    takes the item type from the stored item; requiring `itemType` rejects it
    and the client stops with "Made no progress during upload".
    """

    @pytest.mark.parametrize("item_type", ["note", "attachment"])
    @pytest.mark.parametrize("method", ["POST", "PATCH"])
    async def test_reparenting_preserves_omitted_note_content(
        self,
        client: httpx2.AsyncClient,
        session: AsyncSession,
        library: Library,
        item_type: str,
        method: str,
    ) -> None:
        await make_item(session, library, key="PARENT23")
        await make_item(
            session,
            library,
            key="CHILD234",
            version=10,
            item_type=item_type,
            fields={"note": "<p>研究</p>"},
        )
        payload = {"key": "CHILD234", "version": 10, "parentItem": "PARENT23"}
        response = await client.request(
            method,
            "/users/1/items" if method == "POST" else "/users/1/items/CHILD234",
            headers=JSON,
            json=[payload] if method == "POST" else payload,
        )
        assert response.status_code in (200, 204)
        if method == "POST":
            assert response.json()["failed"] == {}
        data = (await client.get("/users/1/items/CHILD234", headers=AUTH)).json()["data"]
        assert data["parentItem"] == "PARENT23"
        assert data["note"] == "<p>研究</p>"

        response = await client.patch(
            "/users/1/items/CHILD234",
            headers=JSON,
            json={"version": data["version"], "note": ""},
        )
        assert response.status_code == 204
        assert (await client.get("/users/1/items/CHILD234", headers=AUTH)).json()["data"][
            "note"
        ] == ""

    async def test_a_partial_object_updates_the_stored_item(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345", version=10, fields={"title": "Kept"})

        response = await client.post(
            "/users/1/items",
            headers=JSON,
            json=[{"key": "AAAA2345", "version": 10, "accessDate": "2026-01-01T00:00:00Z"}],
        )

        assert response.status_code == 200
        assert response.json()["failed"] == {}
        data = (await client.get("/users/1/items/AAAA2345", headers=AUTH)).json()["data"]
        assert data["itemType"] == "book"
        assert data["title"] == "Kept"
        assert data["accessDate"] == "2026-01-01T00:00:00Z"

    async def test_the_exact_upload_the_client_sent(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        # Copied from a real sync: opening a snapshot updates lastRead only.
        await make_item(session, library, key="IJ7GDYP9", version=12, item_type="attachment")

        response = await client.post(
            "/users/1/items",
            headers=JSON,
            json=[
                {
                    "key": "IJ7GDYP9",
                    "version": 12,
                    "lastRead": 1785524654,
                    "dateModified": "2026-07-31T18:48:01Z",
                }
            ],
        )

        assert response.json()["failed"] == {}
        data = (await client.get("/users/1/items/IJ7GDYP9", headers=AUTH)).json()["data"]
        assert data["lastRead"] == 1785524654

    async def test_a_new_item_still_needs_an_item_type(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        # Only an existing key makes an object partial.
        body = (
            await client.post(
                "/users/1/items", headers=JSON, json=[{"key": "ZZZZ2345", "version": 0}]
            )
        ).json()

        assert body["failed"]["0"]["code"] == 400
        assert "itemType" in body["failed"]["0"]["message"]

    async def test_an_object_with_no_key_at_all_needs_an_item_type(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        body = (await client.post("/users/1/items", headers=JSON, json=[{}])).json()

        assert body["failed"]["0"]["code"] == 400

    async def test_a_partial_update_leaves_other_fields_alone(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(
            session,
            library,
            key="AAAA2345",
            version=10,
            fields={"title": "Moby-Dick", "publisher": "Harper"},
            creators=[("author", "Herman", "Melville")],
        )

        await client.post(
            "/users/1/items",
            headers=JSON,
            json=[{"key": "AAAA2345", "version": 10, "publisher": "Penguin"}],
        )

        data = (await client.get("/users/1/items/AAAA2345", headers=AUTH)).json()["data"]
        assert data["title"] == "Moby-Dick"
        assert data["publisher"] == "Penguin"
        assert data["creators"][0]["lastName"] == "Melville"

    async def test_a_stale_version_in_a_partial_object_is_refused(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345", version=10)

        body = (
            await client.post(
                "/users/1/items", headers=JSON, json=[{"key": "AAAA2345", "version": 3}]
            )
        ).json()

        assert body["failed"]["0"]["code"] == 412

    async def test_last_read_is_accepted_on_an_attachment(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        body = (
            await client.post(
                "/users/1/items",
                headers=JSON,
                json=[
                    {
                        "itemType": "attachment",
                        "linkMode": "imported_url",
                        "title": "Snapshot",
                        "lastRead": 1785524654,
                    }
                ],
            )
        ).json()

        assert body["failed"] == {}
        assert body["successful"]["0"]["data"]["lastRead"] == 1785524654

    async def test_a_patch_that_changes_the_type_keeps_the_rest(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """The one patch that carries `itemType`, and the one that lost data.

        `DataObjectUtilities.patch` drops every property equal to the cached
        copy, so a type change uploads as `{key, version, itemType}` and
        nothing else. Read as a replacement that emptied the item: title,
        publisher, creators, tags and collection membership all went. Upstream
        passes `$partialUpdate = true` for every object in a POST batch, so it
        sets what is there and leaves out what is not.
        """
        item = await make_item(
            session,
            library,
            key="AAAA2345",
            version=10,
            fields={"title": "Moby-Dick", "publisher": "Harper"},
            creators=[("author", "Herman", "Melville")],
        )
        await tag_item(session, library, item, "fiction")
        await make_collection(session, library, key="CCCC2345", name="Whales", items=[item])

        response = await client.post(
            "/users/1/items",
            headers=JSON,
            json=[{"key": "AAAA2345", "version": 10, "itemType": "journalArticle"}],
        )

        assert response.json()["failed"] == {}
        data = (await client.get("/users/1/items/AAAA2345", headers=AUTH)).json()["data"]
        assert data["itemType"] == "journalArticle"
        assert data["title"] == "Moby-Dick"
        assert data["publisher"] == "Harper"
        assert data["creators"][0]["lastName"] == "Melville"
        assert data["tags"] == [{"tag": "fiction"}]
        assert data["collections"] == ["CCCC2345"]

    async def test_a_replacing_put_still_clears_what_it_leaves_out(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """`PUT` is the replacing write, and stays one."""
        await make_item(
            session,
            library,
            key="AAAA2345",
            version=10,
            fields={"title": "Moby-Dick", "publisher": "Harper"},
        )

        await client.put(
            "/users/1/items/AAAA2345",
            headers=JSON,
            json={"itemType": "book", "version": 10, "title": "Moby-Dick"},
        )

        data = (await client.get("/users/1/items/AAAA2345", headers=AUTH)).json()["data"]
        assert data["title"] == "Moby-Dick"
        assert "publisher" not in data


class TestTakingAChildOutFromUnderItsParent:
    """`parentItem: false` in a patch makes a child top-level.

    The desktop sends exactly that when a note or attachment is moved out to
    the library (`DataObjectUtilities.patch` turns a parent that went away
    into `false`). Read as absent, the item stayed a child here and on every
    other client, while the desktop believed it had synced.
    """

    async def child(self, session: AsyncSession, library: Library) -> None:
        parent = await make_item(session, library, key="AAAA2345", version=10)
        await make_item(
            session, library, key="BBBB2345", item_type="note", parent=parent, version=10
        )
        await session.commit()

    async def parent_of(self, client: httpx2.AsyncClient) -> object:
        data = (await client.get("/users/1/items/BBBB2345", headers=AUTH)).json()["data"]
        return data.get("parentItem")

    async def test_a_patch_in_a_batch_takes_it_out(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await self.child(session, library)

        body = (
            await client.post(
                "/users/1/items",
                headers=JSON,
                json=[{"key": "BBBB2345", "version": 10, "parentItem": False}],
            )
        ).json()

        assert body["unchanged"] == {}
        assert "parentItem" not in body["successful"]["0"]["data"]
        assert await self.parent_of(client) is None

    async def test_a_single_patch_takes_it_out(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await self.child(session, library)

        response = await client.patch(
            "/users/1/items/BBBB2345",
            headers=JSON | {"If-Unmodified-Since-Version": "10"},
            json={"parentItem": False},
        )

        assert response.status_code == 204
        assert await self.parent_of(client) is None

    async def test_collections_on_a_child_take_it_out_too(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """Upstream's "implicit parentItem: false", for a client bug it names.

        Attachments going through PDF metadata retrieval are uploaded again as
        standalone in a collection without `parentItem: false`; a child cannot
        be in a collection, so `collections` says it is a child no longer.
        """
        await self.child(session, library)
        await make_collection(session, library, key="CCCC2345")
        await session.commit()

        body = (
            await client.post(
                "/users/1/items",
                headers=JSON,
                json=[{"key": "BBBB2345", "version": 10, "collections": ["CCCC2345"]}],
            )
        ).json()

        assert body["failed"] == {}
        assert await self.parent_of(client) is None
        data = (await client.get("/users/1/items/BBBB2345", headers=AUTH)).json()["data"]
        assert data["collections"] == ["CCCC2345"]

    async def test_leaving_it_out_leaves_the_parent(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await self.child(session, library)

        await client.post(
            "/users/1/items",
            headers=JSON,
            json=[{"key": "BBBB2345", "version": 10, "note": "<p>edited</p>"}],
        )

        assert await self.parent_of(client) == "AAAA2345"


class TestChangingTheType:
    """A patch that changes an item's type, as upstream's `setType` takes it.

    The desktop maps fields itself and uploads the result: the new type, the
    fields that moved, and every field the new type lacks blanked as `""`. A
    type-only patch from any other client leaves the mapping to the server,
    which moves a field to its new type's equivalent through their shared base
    field and clears what has no place.
    """

    async def book(self, session: AsyncSession, library: Library) -> None:
        await make_item(
            session,
            library,
            key="AAAA2345",
            version=10,
            fields={"title": "SICP", "edition": "2", "publisher": "MIT Press", "ISBN": "x"},
            creators=[("author", "Harold", "Abelson"), ("editor", "Ed", "Itor")],
        )
        await session.commit()

    async def patch(self, client: httpx2.AsyncClient, **data: object) -> dict[str, Any]:
        body = (
            await client.post(
                "/users/1/items",
                headers=JSON,
                json=[{"key": "AAAA2345", "version": 10, **data}],
            )
        ).json()
        assert body["failed"] == {}, body["failed"]
        return dict(body["successful"]["0"]["data"])

    async def test_the_desktop_s_patch_blanks_what_the_new_type_lacks(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """`DataObjectUtilities.patch` blanks every field that went away."""
        await self.book(session, library)

        data = await self.patch(
            client,
            itemType="report",
            edition="",
            publisher="",
            institution="MIT Press",
        )

        assert data["itemType"] == "report"
        assert data["institution"] == "MIT Press"
        assert data["title"] == "SICP"
        assert not {"edition", "publisher"} & set(data)

    async def test_a_type_alone_moves_fields_through_their_base(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await self.book(session, library)

        data = await self.patch(client, itemType="report")

        assert data["institution"] == "MIT Press"
        # Both types have these, so they stay as they were.
        assert data["title"] == "SICP"
        assert data["ISBN"] == "x"
        assert not {"edition", "publisher"} & set(data)

    async def test_what_was_sent_wins_over_what_would_move(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await self.book(session, library)

        data = await self.patch(client, itemType="report", institution="Elsewhere")

        assert data["institution"] == "Elsewhere"

    async def test_creators_the_new_type_lacks_become_contributors(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """Upstream resets them to contributor, which every type has."""
        await self.book(session, library)

        data = await self.patch(client, itemType="film")

        assert [creator["creatorType"] for creator in data["creators"]] == [
            "contributor",
            "contributor",
        ]
        assert data["creators"][0]["lastName"] == "Abelson"

    async def test_creators_sent_with_the_type_are_taken_as_sent(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await self.book(session, library)

        data = await self.patch(
            client,
            itemType="film",
            creators=[{"creatorType": "director", "firstName": "Harold", "lastName": "Abelson"}],
        )

        assert data["creators"] == [
            {"creatorType": "director", "firstName": "Harold", "lastName": "Abelson"}
        ]

    async def test_null_clears_a_field_the_type_lacks_too(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await self.book(session, library)

        data = await self.patch(client, itemType="report", edition=None)

        assert "edition" not in data

    async def test_a_value_for_a_field_the_type_lacks_is_still_refused(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await self.book(session, library)

        body = (
            await client.post(
                "/users/1/items",
                headers=JSON,
                json=[{"key": "AAAA2345", "version": 10, "itemType": "report", "edition": "3"}],
            )
        ).json()

        assert body["failed"]["0"]["code"] == 400

    async def test_a_blank_field_the_type_lacks_on_a_new_item_is_ignored(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        """Upstream turns `""` into false before asking whether the field fits."""
        body = (
            await client.post(
                "/users/1/items", headers=JSON, json=[{"itemType": "report", "edition": ""}]
            )
        ).json()

        assert body["failed"] == {}
        assert "edition" not in body["successful"]["0"]["data"]


class TestAPatchClearsWhatItSendsEmpty:
    """An empty array is a property that was mentioned, and it means "none".

    `updateFromJSON` iterates the properties the object actually carries --
    `foreach ($json as $key=>$val)` -- and hands each straight to its setter,
    so `collections: []` reaches `setCollections([])` and empties the list.
    Only a property that is *absent* is left alone. altero read empty and
    absent as the same thing, and so could never take an item out of its last
    collection, off its last tag, or away from its last creator.

    The desktop client relies on this on the ordinary path: saving through the
    connector and then moving the target to the library root uploads
    `{key, version, collections: [], dateModified}`. Ignored, the item comes
    back still filed, the client re-files it locally from the answer, and the
    next sync uploads the same patch again -- for good.
    """

    async def test_an_empty_collections_array_files_the_item_nowhere(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        item = await make_item(session, library, key="AAAA2345", version=10)
        await make_collection(session, library, key="CCCC2345", name="Whales", items=[item])

        response = await client.post(
            "/users/1/items",
            headers=JSON,
            json=[{"key": "AAAA2345", "version": 10, "collections": []}],
        )

        assert response.json()["failed"] == {}
        data = (await client.get("/users/1/items/AAAA2345", headers=AUTH)).json()["data"]
        assert data["collections"] == []

    async def test_the_upload_the_connector_sends_when_the_target_moves_to_the_root(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        # Copied from a real sync: an item saved into a collection, then the
        # connector's save target changed to the library itself.
        item = await make_item(session, library, key="EIZTUZZL", version=18)
        await make_collection(session, library, key="RPISFQKW", name="Coll2", items=[item])

        response = await client.post(
            "/users/1/items",
            headers=JSON,
            json=[
                {
                    "key": "EIZTUZZL",
                    "version": 18,
                    "collections": [],
                    "dateModified": "2026-08-10T12:34:10Z",
                }
            ],
        )

        assert response.json()["failed"] == {}
        assert response.json()["successful"]["0"]["data"]["collections"] == []

    async def test_an_empty_tags_array_takes_the_last_tag_off(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        item = await make_item(session, library, key="AAAA2345", version=10)
        await tag_item(session, library, item, "fiction")

        response = await client.post(
            "/users/1/items", headers=JSON, json=[{"key": "AAAA2345", "version": 10, "tags": []}]
        )

        assert response.json()["failed"] == {}
        data = (await client.get("/users/1/items/AAAA2345", headers=AUTH)).json()["data"]
        assert data["tags"] == []

    async def test_an_empty_creators_array_takes_the_last_creator_off(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(
            session,
            library,
            key="AAAA2345",
            version=10,
            creators=[("author", "Herman", "Melville")],
        )

        response = await client.post(
            "/users/1/items",
            headers=JSON,
            json=[{"key": "AAAA2345", "version": 10, "creators": []}],
        )

        assert response.json()["failed"] == {}
        data = (await client.get("/users/1/items/AAAA2345", headers=AUTH)).json()["data"]
        # Response JSON calls upstream's toJSON with includeEmpty=true. An
        # omitted list would make an already-synced desktop retain its authors.
        assert data["creators"] == []

    async def test_an_empty_relations_map_takes_the_last_relation_off(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """`DataObjectUtilities.patch` sends `relations: {}` rather than omitting it."""
        await client.post(
            "/users/1/items",
            headers=JSON,
            json=[
                {
                    "key": "AAAA2345",
                    "itemType": "book",
                    "version": 0,
                    "relations": {"dc:replaces": "http://zotero.org/users/1/items/BBBB2345"},
                }
            ],
        )

        response = await client.post(
            "/users/1/items",
            headers=JSON,
            json=[{"key": "AAAA2345", "version": 11, "relations": {}}],
        )

        assert response.json()["failed"] == {}
        data = (await client.get("/users/1/items/AAAA2345", headers=AUTH)).json()["data"]
        assert data["relations"] == {}

    async def test_a_patch_that_stays_silent_still_leaves_them_alone(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """The other half of the rule, and the one a type change depends on."""
        item = await make_item(
            session,
            library,
            key="AAAA2345",
            version=10,
            creators=[("author", "Herman", "Melville")],
        )
        await tag_item(session, library, item, "fiction")
        await make_collection(session, library, key="CCCC2345", name="Whales", items=[item])

        response = await client.post(
            "/users/1/items",
            headers=JSON,
            json=[{"key": "AAAA2345", "version": 10, "publisher": "Penguin"}],
        )

        assert response.json()["failed"] == {}
        data = (await client.get("/users/1/items/AAAA2345", headers=AUTH)).json()["data"]
        assert data["collections"] == ["CCCC2345"]
        assert data["tags"] == [{"tag": "fiction"}]
        assert data["creators"][0]["lastName"] == "Melville"


class TestARestatedDateModified:
    """An item read, changed and sent back whole carries the date it was read
    with. Zotero means the date it sends; nobody else is taken to."""

    OLD = "2019-06-02T11:30:00Z"

    async def edited(
        self, client: httpx2.AsyncClient, agent: str, change: dict[str, Any], *, batch: bool
    ) -> str:
        headers = AUTH | {"User-Agent": agent}
        made = await client.post(
            "/users/1/items",
            headers=headers,
            json=[{"itemType": "book", "title": "Before", "dateModified": self.OLD}],
        )
        item = made.json()["successful"]["0"]["data"]
        assert item["dateModified"] == self.OLD
        where = f"/users/1/items/{item['key']}"
        if batch:
            await client.post("/users/1/items", headers=headers, json=[item | change])
        else:
            await client.put(where, headers=headers, json=item | change)
        now = (await client.get(where, headers=AUTH)).json()
        assert now["version"] > item["version"]
        return now["data"]["dateModified"]

    @pytest.mark.parametrize("batch", [False, True])
    async def test_an_edit_by_another_client_is_dated(
        self, client: httpx2.AsyncClient, library: Library, batch: bool
    ) -> None:
        after = await self.edited(client, "Pyzotero/1.6", {"title": "After"}, batch=batch)
        assert after != self.OLD

    @pytest.mark.parametrize("batch", [False, True])
    async def test_what_zotero_says_stands(
        self, client: httpx2.AsyncClient, library: Library, batch: bool
    ) -> None:
        agent = "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Zotero/10.0"
        assert await self.edited(client, agent, {"title": "After"}, batch=batch) == self.OLD

    async def test_another_date_stands_whoever_sends_it(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        change = {"title": "After", "dateModified": "2020-01-01T00:00:00Z"}
        after = await self.edited(client, "Pyzotero/1.6", change, batch=False)
        assert after == "2020-01-01T00:00:00Z"

    async def test_filing_is_still_no_edit(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        change = {"relations": {"dc:relation": "http://zotero.org/users/1/items/ABCD2345"}}
        assert await self.edited(client, "Pyzotero/1.6", change, batch=False) == self.OLD
