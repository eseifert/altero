"""Writing collections, saved searches and tags, and the delete log."""

from typing import Any, ClassVar

import httpx2
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from altero.models import Library, LibraryType
from altero.services.auth import get_library
from tests.factories import (
    make_api_key,
    make_collection,
    make_item,
    make_search,
    make_user,
    tag_item,
)

KEY = "P9NiFoyLeZu2bZNvvuQPDWsd"
AUTH = {"Zotero-API-Key": KEY}
JSON = AUTH | {"Content-Type": "application/json"}
VERSIONED = AUTH | {"If-Unmodified-Since-Version": "10"}


@pytest.fixture
async def library(session: AsyncSession) -> Library:
    await make_user(session, user_id=1)
    await make_api_key(session, key=KEY, user_id=1)
    library = await get_library(session, LibraryType.USER, 1)
    library.version = 10
    await session.commit()
    return library


class TestAPostedBatchIsPatches:
    """An object in a POST batch that names an existing one is a diff.

    `Zotero_DataObjects::updateMultipleFromJSON` passes `$partialUpdate = true`
    for every object in the batch, and validation is relaxed with
    `$partialUpdate && $exists`, so an object that names one already stored may
    leave out anything it is not changing.

    This is not a corner of the protocol. The desktop client uploads a *patch*
    whenever it has the previous version cached -- `syncEngine.js` reads
    `syncCache` and passes it as `patchBase` -- so a collection sent to the
    trash arrives as `{key, version, deleted}` and nothing else. Refusing that
    stops the upload, and the client answers "made no progress" and gives up on
    the whole library.
    """

    async def test_trashing_a_collection_needs_no_name(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_collection(session, library, key="AAAA2345", name="more", version=10)

        response = await client.post(
            "/users/1/collections",
            headers=JSON,
            json=[{"key": "AAAA2345", "version": 10, "deleted": True}],
        )

        assert response.json()["failed"] == {}
        body = (await client.get("/users/1/collections/AAAA2345", headers=AUTH)).json()
        assert body["data"]["deleted"] == 1
        assert body["data"]["name"] == "more"

    async def test_trashing_a_search_needs_no_name(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_search(
            session,
            library,
            key="AAAA2345",
            name="Whales",
            version=10,
            conditions=[("title", "contains", "whale")],
        )

        response = await client.post(
            "/users/1/searches",
            headers=JSON,
            json=[{"key": "AAAA2345", "version": 10, "deleted": True}],
        )

        assert response.json()["failed"] == {}
        body = (await client.get("/users/1/searches/AAAA2345", headers=AUTH)).json()
        assert body["data"]["deleted"] == 1
        assert body["data"]["name"] == "Whales"
        assert body["data"]["conditions"][0]["value"] == "whale"

    async def test_a_patch_leaves_the_parent_where_it_was(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        parent = await make_collection(session, library, key="AAAA2345", name="Whales")
        await make_collection(session, library, key="BBBB2345", name="more", parent=parent)

        await client.post(
            "/users/1/collections",
            headers=JSON,
            json=[{"key": "BBBB2345", "version": 1, "deleted": True}],
        )

        body = (await client.get("/users/1/collections/BBBB2345", headers=AUTH)).json()
        assert body["data"]["parentCollection"] == "AAAA2345"

    async def test_a_new_collection_still_needs_a_name(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        """Only an object that exists may leave things out."""
        body = (
            await client.post(
                "/users/1/collections", headers=JSON, json=[{"key": "AAAA2345", "version": 0}]
            )
        ).json()

        assert body["failed"]["0"]["code"] == 400

    async def test_a_new_search_still_needs_its_conditions(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        body = (
            await client.post("/users/1/searches", headers=JSON, json=[{"name": "Whales"}])
        ).json()

        assert body["failed"]["0"]["code"] == 400

    async def test_a_patch_that_renames_leaves_the_rest_alone(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_search(
            session,
            library,
            key="AAAA2345",
            name="Whales",
            version=10,
            conditions=[("title", "contains", "whale")],
        )

        await client.post(
            "/users/1/searches",
            headers=JSON,
            json=[{"key": "AAAA2345", "version": 10, "name": "Cetaceans"}],
        )

        body = (await client.get("/users/1/searches/AAAA2345", headers=AUTH)).json()
        assert body["data"]["name"] == "Cetaceans"
        assert body["data"]["conditions"][0]["value"] == "whale"


class TestAKeyedObjectStatesItsVersion:
    """A batch without `If-Unmodified-Since-Version` needs one per keyed object.

    Upstream's `checkJSONObjectVersion` with `$requireVersion = 1`: an object
    naming a key, existing or not, must carry `version` unless the request
    sent the header, and fails alone with 428 (version.test.js "should require
    version for patching existing object" and "... missing object"). The
    desktop always sends the header.
    """

    BODIES: ClassVar[dict[str, dict[str, Any]]] = {
        "items": {"itemType": "book", "title": "Changed"},
        "collections": {"name": "Changed"},
        "searches": {
            "name": "Changed",
            "conditions": [{"condition": "title", "operator": "contains", "value": "x"}],
        },
    }
    MAKE: ClassVar[dict[str, Any]] = {
        "items": make_item,
        "collections": make_collection,
        "searches": make_search,
    }

    @pytest.mark.parametrize("kind", ["items", "collections", "searches"])
    async def test_an_existing_object_without_one_is_428(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library, kind: str
    ) -> None:
        await self.MAKE[kind](session, library, key="AAAA2345")

        response = await client.post(
            f"/users/1/{kind}", headers=JSON, json=[{"key": "AAAA2345", **self.BODIES[kind]}]
        )

        assert response.json()["failed"]["0"]["code"] == 428
        assert response.headers["Last-Modified-Version"] == "10"

    @pytest.mark.parametrize("kind", ["items", "collections", "searches"])
    async def test_a_new_object_named_by_key_without_one_is_428(
        self, client: httpx2.AsyncClient, library: Library, kind: str
    ) -> None:
        response = await client.post(
            f"/users/1/{kind}", headers=JSON, json=[{"key": "AAAA2345", **self.BODIES[kind]}]
        )

        assert response.json()["failed"]["0"]["code"] == 428

    @pytest.mark.parametrize("kind", ["items", "collections", "searches"])
    async def test_the_header_stands_in_for_it(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library, kind: str
    ) -> None:
        await self.MAKE[kind](session, library, key="AAAA2345")

        response = await client.post(
            f"/users/1/{kind}",
            headers=JSON | {"If-Unmodified-Since-Version": "10"},
            json=[
                {"key": "AAAA2345", **self.BODIES[kind]},
                {"key": "BBBB2345", **self.BODIES[kind]},
            ],
        )

        assert response.json()["failed"] == {}
        assert len(response.json()["successful"]) == 2

    @pytest.mark.parametrize("kind", ["items", "collections", "searches"])
    async def test_an_object_without_a_key_needs_neither(
        self, client: httpx2.AsyncClient, library: Library, kind: str
    ) -> None:
        response = await client.post(f"/users/1/{kind}", headers=JSON, json=[self.BODIES[kind]])

        assert response.json()["failed"] == {}


class TestWhatABodyStates:
    """`Zotero_API::processJSONObjectKey` and `checkJSONObjectVersion`."""

    KINDS: ClassVar = ["items", "collections", "searches"]

    @pytest.fixture
    async def stored(self, session: AsyncSession, library: Library) -> None:
        await make_item(session, library, key="AAAA2345", version=10)
        await make_collection(session, library, key="AAAA2345", name="Old", version=10)
        await make_search(session, library, key="AAAA2345", name="Old", version=10)

    @pytest.mark.parametrize("kind", KINDS)
    @pytest.mark.usefixtures("stored")
    async def test_another_key_than_the_address_is_refused(
        self, client: httpx2.AsyncClient, kind: str
    ) -> None:
        url = f"/users/1/{kind}/AAAA2345"

        refused = await client.patch(url, headers=VERSIONED, json={"key": "BBBB2345"})
        same = await client.patch(url, headers=VERSIONED, json={"key": "AAAA2345"})

        assert refused.status_code == 409
        assert "does not match" in refused.text
        assert same.status_code == 204

    @pytest.mark.parametrize("kind", KINDS)
    @pytest.mark.parametrize(
        ("version", "status"), [("10", 204), ("9", 412), ("abc", 400), (True, 400), (9.5, 400)]
    )
    @pytest.mark.usefixtures("stored")
    async def test_a_version_may_be_text_but_must_be_a_number(
        self, client: httpx2.AsyncClient, kind: str, version: object, status: int
    ) -> None:
        response = await client.patch(
            f"/users/1/{kind}/AAAA2345", headers=JSON, json={"version": version}
        )

        assert response.status_code == status, response.text

    async def test_a_setting_reads_its_version_the_same_way(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        url = "/users/1/settings/tagColors"
        await client.put(url, headers=JSON, json={"value": [{"name": "b", "color": "#00FF00"}]})
        version = (await client.get(url, headers=AUTH)).json()["version"]
        value = [{"name": "a", "color": "#FF0000"}]

        malformed = await client.put(url, headers=JSON, json={"value": value, "version": "x"})
        accepted = await client.put(
            url, headers=JSON, json={"value": value, "version": str(version)}
        )

        assert (malformed.status_code, accepted.status_code) == (400, 204)


class TestAWriteByKeyToAMissingObject:
    """Upstream's `checkSingleObjectWriteVersion` when the key names nothing.

    A version above 0 expected the object to exist, so it is refused with 412
    (version.test.js "should reject patch missing object with version header");
    a `PATCH` stating no version at all is a 404, as it does not say it means to
    create. Version 0, or a `PUT` without one, creates the object.
    """

    BODIES = TestAKeyedObjectStatesItsVersion.BODIES
    NAMES: ClassVar[dict[str, str]] = {
        "items": "Item",
        "collections": "Collection",
        "searches": "Search",
    }

    @pytest.mark.parametrize("method", ["PUT", "PATCH"])
    @pytest.mark.parametrize("kind", ["items", "collections", "searches"])
    @pytest.mark.parametrize("where", ["header", "body"])
    async def test_a_version_above_0_is_412(
        self, client: httpx2.AsyncClient, library: Library, method: str, kind: str, where: str
    ) -> None:
        stated = (
            ({"If-Unmodified-Since-Version": "123"}, self.BODIES[kind])
            if where == "header"
            else ({}, {**self.BODIES[kind], "version": 123})
        )

        response = await client.request(
            method, f"/users/1/{kind}/AAAA2345", headers=JSON | stated[0], json=stated[1]
        )

        assert response.status_code == 412
        assert response.text == f"{self.NAMES[kind]} not found (expected version 123)"
        assert (await client.get(f"/users/1/{kind}/AAAA2345", headers=AUTH)).status_code == 404

    @pytest.mark.parametrize("kind", ["items", "collections", "searches"])
    async def test_a_patch_without_a_version_is_404(
        self, client: httpx2.AsyncClient, library: Library, kind: str
    ) -> None:
        response = await client.patch(
            f"/users/1/{kind}/AAAA2345", headers=JSON, json=self.BODIES[kind]
        )

        assert response.status_code == 404
        assert response.text == (
            f"{self.NAMES[kind]} not found (to create, use If-Unmodified-Since-Version: 0, "
            "JSON 'version' 0, or PUT method)"
        )
        assert (await client.get(f"/users/1/{kind}/AAAA2345", headers=AUTH)).status_code == 404

    @pytest.mark.parametrize(
        ("method", "headers"),
        [
            ("PUT", {}),
            ("PUT", {"If-Unmodified-Since-Version": "0"}),
            ("PATCH", {"If-Unmodified-Since-Version": "0"}),
        ],
    )
    @pytest.mark.parametrize("kind", ["items", "collections", "searches"])
    async def test_version_0_or_a_put_without_one_creates_it(
        self,
        client: httpx2.AsyncClient,
        library: Library,
        method: str,
        headers: dict[str, str],
        kind: str,
    ) -> None:
        response = await client.request(
            method, f"/users/1/{kind}/AAAA2345", headers=JSON | headers, json=self.BODIES[kind]
        )

        assert response.status_code == 204, response.text
        assert (await client.get(f"/users/1/{kind}/AAAA2345", headers=AUTH)).status_code == 200


class TestCollectionWrites:
    async def test_a_collection_is_created(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        response = await client.post(
            "/users/1/collections", headers=JSON, json=[{"name": "Fiction"}]
        )

        assert response.status_code == 200
        created = response.json()["successful"]["0"]
        assert created["data"]["name"] == "Fiction"
        assert created["data"]["parentCollection"] is False
        assert created["version"] == 11

    @pytest.mark.parametrize("method", ["PUT", "PATCH"])
    async def test_one_is_created_by_its_key_at_version_0(
        self, client: httpx2.AsyncClient, library: Library, method: str
    ) -> None:
        """As items and saved searches are (object.test.js "should create object
        by PUT", version.test.js "... patch missing object with version 0")."""
        response = await client.request(
            method,
            "/users/1/collections/AAAA2345",
            headers=JSON | {"If-Unmodified-Since-Version": "0"},
            json={"name": "Fiction"},
        )

        assert response.status_code == 204, response.text
        assert response.headers["Last-Modified-Version"] == "11"
        created = (await client.get("/users/1/collections/AAAA2345", headers=AUTH)).json()
        assert created["data"]["name"] == "Fiction"

    async def test_a_nested_collection_is_created(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_collection(session, library, key="AAAA2345", name="Parent")

        body = (
            await client.post(
                "/users/1/collections",
                headers=JSON,
                json=[{"name": "Child", "parentCollection": "AAAA2345"}],
            )
        ).json()

        assert body["successful"]["0"]["data"]["parentCollection"] == "AAAA2345"

    async def test_a_collection_without_a_name_is_rejected(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        body = (await client.post("/users/1/collections", headers=JSON, json=[{}])).json()

        assert body["failed"]["0"]["code"] == 400

    async def test_a_name_too_long_fails_that_collection_only(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        """PostgreSQL refused the whole batch; upstream refuses the one object.

        The desktop quotes ``data.value`` and offers to show the collection.
        """
        name = "Ä" * 256
        response = await client.post(
            "/users/1/collections",
            headers=JSON,
            json=[{"name": "Fine"}, {"name": name}, {"name": "x" * 255}],
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert set(body["successful"]) == {"0", "2"}
        failure = body["failed"]["1"]
        quoted = f"{name[:50]}\N{HORIZONTAL ELLIPSIS}"
        assert failure["code"] == 413
        assert failure["message"] == f"Collection name '{quoted}' too long"
        assert failure["data"] == {"value": quoted}

    async def test_an_unknown_parent_is_rejected(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        body = (
            await client.post(
                "/users/1/collections",
                headers=JSON,
                json=[{"name": "Child", "parentCollection": "ZZZZ2345"}],
            )
        ).json()

        # Upstream's shape, which the desktop reads to upload the parent it
        # has and the server lacks (`_checkObjectUploadError`).
        assert body["failed"]["0"] == {
            "code": 409,
            "message": "Parent collection ZZZZ2345 not found",
            "data": {"collection": "ZZZZ2345"},
        }

    async def test_a_collection_is_replaced(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_collection(session, library, key="AAAA2345", name="Old", version=10)

        response = await client.put(
            "/users/1/collections/AAAA2345",
            headers=JSON,
            json={"name": "New", "version": 10},
        )

        assert response.status_code == 204
        body = (await client.get("/users/1/collections/AAAA2345", headers=AUTH)).json()
        assert body["data"]["name"] == "New"

    async def test_replacing_with_a_stale_version_is_rejected(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_collection(session, library, key="AAAA2345", version=10)

        response = await client.put(
            "/users/1/collections/AAAA2345", headers=JSON, json={"name": "New", "version": 2}
        )

        assert response.status_code == 412
        # Upstream names the kind of object, which altero once called an item.
        assert response.text == (
            "Collection has been modified since specified version (expected 2, found 10)"
        )

    async def test_a_version_for_a_collection_never_stored_names_it(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        response = await client.post(
            "/users/1/collections",
            headers=JSON,
            json=[{"key": "AAAA2345", "name": "New", "version": 5}],
        )

        assert response.json()["failed"]["0"]["message"] == (
            "Collection doesn't exist (expected version 5; use 0 instead)"
        )

    async def test_a_collection_is_deleted(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_collection(session, library, key="AAAA2345")

        response = await client.delete("/users/1/collections/AAAA2345", headers=VERSIONED)

        assert response.status_code == 204
        assert (await client.get("/users/1/collections/AAAA2345", headers=AUTH)).status_code == 404

    async def test_deleting_promotes_nested_collections(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        grandparent = await make_collection(session, library, key="AAAA2345")
        parent = await make_collection(session, library, key="BBBB2345", parent=grandparent)
        await make_collection(session, library, key="CCCC2345", parent=parent)

        await client.delete("/users/1/collections/BBBB2345", headers=VERSIONED)

        child = (await client.get("/users/1/collections/CCCC2345", headers=AUTH)).json()
        assert child["data"]["parentCollection"] == "AAAA2345"

    async def test_deleting_without_a_version_is_rejected(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_collection(session, library, key="AAAA2345")

        assert (
            await client.delete("/users/1/collections/AAAA2345", headers=AUTH)
        ).status_code == 428

    async def test_several_collections_are_deleted_by_key(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_collection(session, library, key="AAAA2345")
        await make_collection(session, library, key="BBBB2345")

        response = await client.delete(
            "/users/1/collections?collectionKey=AAAA2345,BBBB2345", headers=VERSIONED
        )

        assert response.status_code == 204
        assert (await client.get("/users/1/collections", headers=AUTH)).json() == []


class TestSearchWrites:
    async def test_a_search_is_created(self, client: httpx2.AsyncClient, library: Library) -> None:
        response = await client.post(
            "/users/1/searches",
            headers=JSON,
            json=[
                {
                    "name": "Whales",
                    "conditions": [
                        {"condition": "title", "operator": "contains", "value": "whale"}
                    ],
                }
            ],
        )

        assert response.status_code == 200
        created = response.json()["successful"]["0"]
        assert created["data"]["name"] == "Whales"
        assert created["data"]["conditions"][0]["value"] == "whale"

    @pytest.mark.parametrize(
        ("change", "code", "message"),
        [
            ({"name": "Ä" * 256}, 413, "Search name cannot be longer than 255 characters"),
            (
                {"condition": "c" * 51},
                400,
                "Search condition cannot be longer than 50 characters",
            ),
            ({"operator": "o" * 26}, 400, "Search operator cannot be longer than 25 characters"),
        ],
    )
    async def test_what_upstream_cannot_store_fails_that_search_only(
        self,
        client: httpx2.AsyncClient,
        library: Library,
        change: dict[str, str],
        code: int,
        message: str,
    ) -> None:
        """PostgreSQL refused the whole batch; upstream refuses the one search."""
        condition = {"condition": "title", "operator": "contains", "value": "whale"}
        fine = {"name": "x" * 255, "conditions": [condition | {"condition": "c" * 50}]}
        long = {"name": change.get("name", "Whales"), "conditions": [condition | change]}
        long["conditions"][0].pop("name", None)
        response = await client.post("/users/1/searches", headers=JSON, json=[fine, long])

        assert response.status_code == 200, response.text
        body = response.json()
        assert set(body["successful"]) == {"0"}
        assert body["failed"]["1"]["code"] == code
        assert body["failed"]["1"]["message"] == message

    async def test_a_search_without_conditions_is_rejected(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        body = (
            await client.post("/users/1/searches", headers=JSON, json=[{"name": "Empty"}])
        ).json()

        assert body["failed"]["0"]["code"] == 400

    async def test_a_search_is_replaced(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_search(
            session,
            library,
            key="AAAA2345",
            name="Old",
            version=10,
            conditions=[("title", "contains", "whale")],
        )

        response = await client.put(
            "/users/1/searches/AAAA2345",
            headers=JSON,
            json={
                "name": "New",
                "version": 10,
                "conditions": [{"condition": "title", "operator": "contains", "value": "squid"}],
            },
        )

        assert response.status_code == 204
        body = (await client.get("/users/1/searches/AAAA2345", headers=AUTH)).json()
        assert body["data"]["name"] == "New"
        assert body["data"]["conditions"][0]["value"] == "squid"

    async def test_patching_a_search_leaves_what_it_does_not_mention(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_search(
            session,
            library,
            key="AAAA2345",
            name="Old",
            version=10,
            conditions=[("title", "contains", "whale")],
        )

        response = await client.patch(
            "/users/1/searches/AAAA2345", headers=JSON, json={"name": "New", "version": 10}
        )

        assert response.status_code == 204
        body = (await client.get("/users/1/searches/AAAA2345", headers=AUTH)).json()
        assert body["data"]["name"] == "New"
        assert body["data"]["conditions"][0]["value"] == "whale"

    async def test_replacing_a_search_needs_its_conditions(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """A `PUT` clears what it leaves out, and a saved search with no
        conditions is not a saved search."""
        await make_search(
            session, library, key="AAAA2345", version=10, conditions=[("title", "is", "x")]
        )

        response = await client.put(
            "/users/1/searches/AAAA2345", headers=JSON, json={"name": "New", "version": 10}
        )

        assert response.status_code == 400

    async def test_patching_a_collection_leaves_what_it_does_not_mention(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        parent = await make_collection(session, library, key="PPPP2345", name="Parent", version=10)
        await make_collection(
            session, library, key="AAAA2345", name="Old", version=10, parent=parent
        )

        response = await client.patch(
            "/users/1/collections/AAAA2345", headers=JSON, json={"name": "New", "version": 10}
        )

        assert response.status_code == 204
        body = (await client.get("/users/1/collections/AAAA2345", headers=AUTH)).json()
        assert body["data"]["name"] == "New"
        assert body["data"]["parentCollection"] == "PPPP2345"

    async def test_replacing_a_collection_clears_its_parent(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        parent = await make_collection(session, library, key="PPPP2345", name="Parent", version=10)
        await make_collection(
            session, library, key="AAAA2345", name="Old", version=10, parent=parent
        )

        await client.put(
            "/users/1/collections/AAAA2345", headers=JSON, json={"name": "New", "version": 10}
        )

        body = (await client.get("/users/1/collections/AAAA2345", headers=AUTH)).json()
        assert body["data"]["parentCollection"] is False

    async def test_moving_a_collection_into_its_descendant_lifts_the_descendant(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """Two desktops moving collections across each other close a loop
        between them; upstream moves the descendant to the top level first,
        so the move lands and no loop forms."""
        outer = await make_collection(session, library, key="DDDD2345", name="Outer", version=10)
        await make_collection(
            session, library, key="EEEE2345", name="Inner", version=10, parent=outer
        )

        response = await client.post(
            "/users/1/collections",
            headers=JSON,
            json=[{"key": "DDDD2345", "version": 10, "parentCollection": "EEEE2345"}],
        )

        assert response.json()["failed"] == {}
        version = int(response.headers["Last-Modified-Version"])
        moved = (await client.get("/users/1/collections/DDDD2345", headers=AUTH)).json()
        lifted = (await client.get("/users/1/collections/EEEE2345", headers=AUTH)).json()
        assert moved["data"]["parentCollection"] == "EEEE2345"
        assert lifted["data"]["parentCollection"] is False
        assert moved["version"] == lifted["version"] == version
        top = await client.get("/users/1/collections/top?format=keys", headers=AUTH)
        assert top.text.split() == ["EEEE2345"]

    @pytest.mark.parametrize("kind", ["collections", "searches"])
    async def test_one_object_s_own_version_is_what_a_delete_compares(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library, kind: str
    ) -> None:
        """As upstream compares for one object: the library moving on since the
        client read this one does not make its copy stale; the object moving does."""
        current = await (make_collection if kind == "collections" else make_search)(
            session, library, key="AAAA2345", version=3
        )
        await make_collection(session, library, key="BBBB2345", version=7)
        assert library.version > 3

        stale = await client.delete(
            f"/users/1/{kind}/BBBB2345" if kind == "collections" else f"/users/1/{kind}/AAAA2345",
            headers=AUTH | {"If-Unmodified-Since-Version": "2"},
        )
        fresh = await client.delete(
            f"/users/1/{kind}/{current.key}", headers=AUTH | {"If-Unmodified-Since-Version": "3"}
        )

        assert stale.status_code == 412
        assert fresh.status_code == 204

    async def test_a_search_is_deleted(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_search(session, library, key="AAAA2345")

        response = await client.delete("/users/1/searches/AAAA2345", headers=VERSIONED)

        assert response.status_code == 204
        assert (await client.get("/users/1/searches/AAAA2345", headers=AUTH)).status_code == 404

    async def test_several_searches_are_deleted_by_key(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_search(session, library, key="AAAA2345")
        await make_search(session, library, key="BBBB2345")

        response = await client.delete(
            "/users/1/searches?searchKey=AAAA2345,BBBB2345", headers=VERSIONED
        )

        assert response.status_code == 204
        assert (await client.get("/users/1/searches", headers=AUTH)).json() == []


class TestDeletingSeveralObjects:
    """Upstream checks a multi-object delete's library version only if one is sent.

    Tags are the exception, and a single object always needs its version.
    pyzotero's `delete_saved_search` sends none.
    """

    @pytest.mark.parametrize(
        ("query", "make"),
        [
            ("items?itemKey", make_item),
            ("collections?collectionKey", make_collection),
            ("searches?searchKey", make_search),
        ],
    )
    async def test_no_version_is_needed(
        self,
        client: httpx2.AsyncClient,
        session: AsyncSession,
        library: Library,
        query: str,
        make: Any,
    ) -> None:
        await make(session, library, key="AAAA2345")

        response = await client.delete(f"/users/1/{query}=AAAA2345", headers=AUTH)

        assert response.status_code == 204
        listing = query.split("?")[0]
        assert (await client.get(f"/users/1/{listing}", headers=AUTH)).json() == []

    @pytest.mark.parametrize(
        "query",
        [
            "items?itemKey=ZZZZ2345",
            "collections?collectionKey=ZZZZ2345",
            "searches?searchKey=ZZZZ2345",
            "tags?tag=nowhere",
            "settings?settingKey=tagColors",
        ],
    )
    async def test_deleting_what_is_not_there_takes_no_version(
        self, client: httpx2.AsyncClient, library: Library, query: str
    ) -> None:
        """A request that changes nothing must not send every client syncing."""
        response = await client.delete(f"/users/1/{query}", headers=VERSIONED)

        assert response.status_code == 204
        assert response.headers["Last-Modified-Version"] == "10"
        listing = await client.get("/users/1/items?format=versions", headers=AUTH)
        assert listing.headers["Last-Modified-Version"] == "10"
        assert (await client.get("/users/1/deleted?since=0", headers=AUTH)).json() == {
            "collections": [],
            "items": [],
            "searches": [],
            "settings": [],
            "tags": [],
        }

    async def test_tags_still_need_one(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        item = await make_item(session, library, key="AAAA2345")
        await tag_item(session, library, item, "fiction")

        response = await client.delete("/users/1/tags?tag=fiction", headers=AUTH)

        assert response.status_code == 428


class TestTagWrites:
    async def test_a_tag_is_deleted(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        item = await make_item(session, library, key="AAAA2345")
        await tag_item(session, library, item, "fiction")

        response = await client.delete("/users/1/tags?tag=fiction", headers=VERSIONED)

        assert response.status_code == 204
        assert (await client.get("/users/1/tags", headers=AUTH)).json() == []

    async def test_deleting_a_tag_leaves_the_item(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        item = await make_item(session, library, key="AAAA2345")
        await tag_item(session, library, item, "fiction")

        await client.delete("/users/1/tags?tag=fiction", headers=VERSIONED)

        body = (await client.get("/users/1/items/AAAA2345", headers=AUTH)).json()
        assert body["data"]["tags"] == []

    async def test_every_item_that_carried_it_is_a_new_version(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """Upstream's `Zotero_Tags::delete` calls `updateVersions` on them.

        A desktop ignores `deleted.tags`, so a deletion made by any other
        client reaches it only as items that changed.
        """
        one = await make_item(session, library, key="AAAA2345")
        two = await make_item(session, library, key="BBBB2345")
        await make_item(session, library, key="CCCC2345")
        await tag_item(session, library, one, "fiction", tag_type=0)
        await tag_item(session, library, two, "fiction", tag_type=1)
        before = (await client.get("/users/1/items/AAAA2345", headers=AUTH)).json()

        response = await client.delete("/users/1/tags?tag=fiction", headers=VERSIONED)

        version = int(response.headers["Last-Modified-Version"])
        changed = (await client.get("/users/1/items?since=10", headers=AUTH)).json()
        assert {entry["key"]: entry["version"] for entry in changed} == {
            "AAAA2345": version,
            "BBBB2345": version,
        }
        after = (await client.get("/users/1/items/AAAA2345", headers=AUTH)).json()
        assert after["data"]["dateModified"] == before["data"]["dateModified"]

    async def test_several_tags_are_deleted_with_alternatives(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        item = await make_item(session, library, key="AAAA2345")
        await tag_item(session, library, item, "fiction")
        await tag_item(session, library, item, "classic")

        response = await client.delete("/users/1/tags?tag=fiction || classic", headers=VERSIONED)

        assert response.status_code == 204
        assert (await client.get("/users/1/tags", headers=AUTH)).json() == []

    async def test_both_types_of_a_name_are_removed(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        one = await make_item(session, library, key="AAAA2345")
        two = await make_item(session, library, key="BBBB2345")
        await tag_item(session, library, one, "shared", tag_type=0)
        await tag_item(session, library, two, "shared", tag_type=1)

        await client.delete("/users/1/tags?tag=shared", headers=VERSIONED)

        assert (await client.get("/users/1/tags", headers=AUTH)).json() == []

    async def test_deleting_without_a_tag_deletes_nothing(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        # The desktop client sends its tag names as `tags`, which its own
        # parameter filter then drops, so the request arrives bare. Upstream
        # answers 204 having done nothing, and the client accepts only 204 or
        # 412 here — a 400 aborts the sync.
        item = await make_item(session, library, key="AAAA2345")
        await tag_item(session, library, item, "fiction")

        response = await client.delete("/users/1/tags", headers=VERSIONED)

        assert response.status_code == 204
        assert [t["tag"] for t in (await client.get("/users/1/tags", headers=AUTH)).json()] == [
            "fiction"
        ]

    async def test_the_plural_parameter_is_also_accepted(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        # Should the client ever stop dropping it, `tags` means the same thing,
        # and its values are joined with a bare `||` rather than a spaced one.
        item = await make_item(session, library, key="AAAA2345")
        await tag_item(session, library, item, "fiction")
        await tag_item(session, library, item, "classic")

        response = await client.delete("/users/1/tags?tags=fiction||classic", headers=VERSIONED)

        assert response.status_code == 204
        assert (await client.get("/users/1/tags", headers=AUTH)).json() == []


class TestRenamingATag:
    """`PATCH <prefix>/tags/<name>`, which upstream does not serve.

    The behaviour copied is the desktop client's `Zotero.Tags.rename`: both
    types of the name are renamed, what they become is manual, and renaming
    onto a name already in use merges into it.
    """

    async def test_the_tag_is_renamed(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        item = await make_item(session, library, key="AAAA2345")
        await tag_item(session, library, item, "ficton")

        response = await client.patch(
            "/users/1/tags/ficton", headers=VERSIONED, json={"tag": "fiction"}
        )

        assert response.status_code == 204
        assert [t["tag"] for t in (await client.get("/users/1/tags", headers=AUTH)).json()] == [
            "fiction"
        ]

    async def test_the_items_carry_the_new_name(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        item = await make_item(session, library, key="AAAA2345")
        await tag_item(session, library, item, "ficton")

        await client.patch("/users/1/tags/ficton", headers=VERSIONED, json={"tag": "fiction"})

        body = (await client.get("/users/1/items/AAAA2345", headers=AUTH)).json()
        assert body["data"]["tags"] == [{"tag": "fiction"}]

    async def test_every_item_that_carried_it_is_a_new_version(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """The only thing that tells a syncing client its items changed."""
        one = await make_item(session, library, key="AAAA2345")
        two = await make_item(session, library, key="BBBB2345")
        untouched = await make_item(session, library, key="CCCC2345")
        await tag_item(session, library, one, "ficton")
        await tag_item(session, library, two, "ficton")
        before = (await client.get("/users/1/items/CCCC2345", headers=AUTH)).json()["version"]

        await client.patch("/users/1/tags/ficton", headers=VERSIONED, json={"tag": "fiction"})

        assert untouched is not None
        changed = (await client.get("/users/1/items?since=10", headers=AUTH)).json()
        assert sorted(entry["key"] for entry in changed) == ["AAAA2345", "BBBB2345"]
        assert (await client.get("/users/1/items/CCCC2345", headers=AUTH)).json()[
            "version"
        ] == before

    async def test_the_client_s_own_timestamp_is_left_alone(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """The client did not do this, so `dateModified` is not the client's."""
        item = await make_item(session, library, key="AAAA2345")
        await tag_item(session, library, item, "ficton")
        before = (await client.get("/users/1/items/AAAA2345", headers=AUTH)).json()

        await client.patch("/users/1/tags/ficton", headers=VERSIONED, json={"tag": "fiction"})

        after = (await client.get("/users/1/items/AAAA2345", headers=AUTH)).json()
        assert after["data"]["dateModified"] == before["data"]["dateModified"]

    async def test_both_types_of_the_name_are_renamed(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        one = await make_item(session, library, key="AAAA2345")
        two = await make_item(session, library, key="BBBB2345")
        await tag_item(session, library, one, "ficton", tag_type=0)
        await tag_item(session, library, two, "ficton", tag_type=1)

        await client.patch("/users/1/tags/ficton", headers=VERSIONED, json={"tag": "fiction"})

        assert [t["tag"] for t in (await client.get("/users/1/tags", headers=AUTH)).json()] == [
            "fiction"
        ]

    async def test_what_it_becomes_is_manual(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """`Zotero.Tags.rename` sets `type=0` on every link it moves."""
        item = await make_item(session, library, key="AAAA2345")
        await tag_item(session, library, item, "ficton", tag_type=1)

        await client.patch("/users/1/tags/ficton", headers=VERSIONED, json={"tag": "fiction"})

        body = (await client.get("/users/1/items/AAAA2345", headers=AUTH)).json()
        assert body["data"]["tags"] == [{"tag": "fiction"}]

    async def test_renaming_onto_an_existing_name_merges(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        one = await make_item(session, library, key="AAAA2345")
        two = await make_item(session, library, key="BBBB2345")
        await tag_item(session, library, one, "ficton")
        await tag_item(session, library, one, "fiction")
        await tag_item(session, library, two, "ficton")

        await client.patch("/users/1/tags/ficton", headers=VERSIONED, json={"tag": "fiction"})

        tags = (await client.get("/users/1/tags", headers=AUTH)).json()
        assert [t["tag"] for t in tags] == ["fiction"]
        assert tags[0]["meta"]["numItems"] == 2
        body = (await client.get("/users/1/items/AAAA2345", headers=AUTH)).json()
        assert body["data"]["tags"] == [{"tag": "fiction"}]

    async def test_it_merges_with_an_automatic_tag_of_that_name_too(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """The new name must end up naming one tag, whatever type it was.

        A name can be two tags here, because the type is on the tag rather than
        on its attachment to an item. The client has it the other way round --
        one row per name, the type on the link -- so its rename cannot leave a
        second tag with the same name, and neither can this.
        """
        one = await make_item(session, library, key="AAAA2345")
        two = await make_item(session, library, key="BBBB2345")
        await tag_item(session, library, one, "ficton", tag_type=0)
        await tag_item(session, library, two, "fiction", tag_type=1)

        await client.patch("/users/1/tags/ficton", headers=VERSIONED, json={"tag": "fiction"})

        tags = (await client.get("/users/1/tags", headers=AUTH)).json()
        assert [(t["tag"], t["meta"]["type"]) for t in tags] == [("fiction", 0)]
        assert tags[0]["meta"]["numItems"] == 2

    async def test_an_absorbed_automatic_tag_leaves_its_items_manual(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """And their JSON changed, so they are a new version like the rest."""
        one = await make_item(session, library, key="AAAA2345")
        two = await make_item(session, library, key="BBBB2345")
        await tag_item(session, library, one, "ficton", tag_type=0)
        await tag_item(session, library, two, "fiction", tag_type=1)

        await client.patch("/users/1/tags/ficton", headers=VERSIONED, json={"tag": "fiction"})

        body = (await client.get("/users/1/items/BBBB2345", headers=AUTH)).json()
        assert body["data"]["tags"] == [{"tag": "fiction"}]
        assert body["version"] == 11

    async def test_four_tags_of_two_names_become_one(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        for index, (key, name, tag_type) in enumerate(
            [
                ("AAAA2345", "ficton", 0),
                ("BBBB2345", "ficton", 1),
                ("CCCC2345", "fiction", 0),
                ("DDDD2345", "fiction", 1),
            ]
        ):
            assert index >= 0
            item = await make_item(session, library, key=key)
            await tag_item(session, library, item, name, tag_type=tag_type)

        await client.patch("/users/1/tags/ficton", headers=VERSIONED, json={"tag": "fiction"})

        tags = (await client.get("/users/1/tags", headers=AUTH)).json()
        assert [(t["tag"], t["meta"]["type"], t["meta"]["numItems"]) for t in tags] == [
            ("fiction", 0, 4)
        ]

    async def test_an_item_already_under_the_new_name_is_left_where_it_is(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """Nothing changed for it, so it is not a new version."""
        one = await make_item(session, library, key="AAAA2345")
        two = await make_item(session, library, key="BBBB2345")
        await tag_item(session, library, one, "ficton")
        await tag_item(session, library, two, "fiction")

        await client.patch("/users/1/tags/ficton", headers=VERSIONED, json={"tag": "fiction"})

        untouched = (await client.get("/users/1/items/BBBB2345", headers=AUTH)).json()
        assert untouched["version"] == 1
        assert untouched["data"]["tags"] == [{"tag": "fiction"}]

    async def test_the_old_name_is_reported_as_deleted(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        item = await make_item(session, library, key="AAAA2345")
        await tag_item(session, library, item, "ficton")

        await client.patch("/users/1/tags/ficton", headers=VERSIONED, json={"tag": "fiction"})

        body = (await client.get("/users/1/deleted?since=10", headers=AUTH)).json()
        assert body["tags"] == ["ficton"]

    async def test_a_name_that_comes_back_stops_being_deleted(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """Otherwise one sync says "remove this tag" and "here it is" at once."""
        item = await make_item(session, library, key="AAAA2345")
        await tag_item(session, library, item, "ficton")

        await client.patch("/users/1/tags/ficton", headers=VERSIONED, json={"tag": "fiction"})
        version = int(
            (await client.get("/users/1/tags", headers=AUTH)).headers["Last-Modified-Version"]
        )
        await client.patch(
            "/users/1/tags/fiction",
            headers=AUTH | {"If-Unmodified-Since-Version": str(version)},
            json={"tag": "ficton"},
        )

        body = (await client.get("/users/1/deleted?since=10", headers=AUTH)).json()
        assert body["tags"] == ["fiction"]

    async def test_one_request_is_one_new_version(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        one = await make_item(session, library, key="AAAA2345")
        two = await make_item(session, library, key="BBBB2345")
        await tag_item(session, library, one, "ficton")
        await tag_item(session, library, two, "ficton")

        response = await client.patch(
            "/users/1/tags/ficton", headers=VERSIONED, json={"tag": "fiction"}
        )

        assert response.headers["Last-Modified-Version"] == "11"

    async def test_the_name_it_already_has_changes_nothing(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        item = await make_item(session, library, key="AAAA2345")
        await tag_item(session, library, item, "fiction")

        response = await client.patch(
            "/users/1/tags/fiction", headers=VERSIONED, json={"tag": " fiction "}
        )

        assert response.status_code == 204
        assert response.headers["Last-Modified-Version"] == "10"

    async def test_an_unknown_tag_is_not_found(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        response = await client.patch(
            "/users/1/tags/ficton", headers=VERSIONED, json={"tag": "fiction"}
        )

        assert response.status_code == 404

    async def test_an_empty_name_is_refused(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        item = await make_item(session, library, key="AAAA2345")
        await tag_item(session, library, item, "ficton")

        response = await client.patch(
            "/users/1/tags/ficton", headers=VERSIONED, json={"tag": "   "}
        )

        assert response.status_code == 400

    async def test_an_absurd_name_is_refused(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        item = await make_item(session, library, key="AAAA2345")
        await tag_item(session, library, item, "ficton")

        response = await client.patch(
            "/users/1/tags/ficton", headers=VERSIONED, json={"tag": "x" * 256}
        )

        assert response.status_code == 400

    async def test_a_body_without_a_name_is_refused(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        item = await make_item(session, library, key="AAAA2345")
        await tag_item(session, library, item, "ficton")

        response = await client.patch("/users/1/tags/ficton", headers=VERSIONED, json={})

        assert response.status_code == 400

    async def test_the_version_header_is_required(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        item = await make_item(session, library, key="AAAA2345")
        await tag_item(session, library, item, "ficton")

        response = await client.patch("/users/1/tags/ficton", headers=JSON, json={"tag": "fiction"})

        assert response.status_code == 428

    async def test_a_stale_version_is_refused(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        item = await make_item(session, library, key="AAAA2345")
        await tag_item(session, library, item, "ficton")

        response = await client.patch(
            "/users/1/tags/ficton",
            headers=AUTH | {"If-Unmodified-Since-Version": "9"},
            json={"tag": "fiction"},
        )

        assert response.status_code == 412
        assert [t["tag"] for t in (await client.get("/users/1/tags", headers=AUTH)).json()] == [
            "ficton"
        ]


class TestDeleteLog:
    async def test_since_is_required(self, client: httpx2.AsyncClient, library: Library) -> None:
        assert (await client.get("/users/1/deleted", headers=AUTH)).status_code == 400

    async def test_an_empty_log_reports_every_group(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        body = (await client.get("/users/1/deleted?since=0", headers=AUTH)).json()

        assert body == {
            "collections": [],
            "items": [],
            "searches": [],
            "settings": [],
            "tags": [],
        }

    async def test_a_deleted_item_is_reported(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345")
        await client.delete("/users/1/items/AAAA2345", headers=VERSIONED)

        body = (await client.get("/users/1/deleted?since=10", headers=AUTH)).json()

        assert body["items"] == ["AAAA2345"]

    async def test_a_deleted_collection_is_reported(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_collection(session, library, key="AAAA2345")
        await client.delete("/users/1/collections/AAAA2345", headers=VERSIONED)

        body = (await client.get("/users/1/deleted?since=10", headers=AUTH)).json()

        assert body["collections"] == ["AAAA2345"]

    async def test_a_deleted_search_is_reported(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_search(session, library, key="AAAA2345")
        await client.delete("/users/1/searches/AAAA2345", headers=VERSIONED)

        body = (await client.get("/users/1/deleted?since=10", headers=AUTH)).json()

        assert body["searches"] == ["AAAA2345"]

    async def test_a_deleted_tag_is_reported_by_name(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        item = await make_item(session, library, key="AAAA2345")
        await tag_item(session, library, item, "fiction")
        await client.delete("/users/1/tags?tag=fiction", headers=VERSIONED)

        body = (await client.get("/users/1/deleted?since=10", headers=AUTH)).json()

        assert body["tags"] == ["fiction"]

    async def test_older_deletions_are_not_reported(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345")
        response = await client.delete("/users/1/items/AAAA2345", headers=VERSIONED)
        version = int(response.headers["Last-Modified-Version"])

        body = (await client.get(f"/users/1/deleted?since={version}", headers=AUTH)).json()

        assert body["items"] == []

    async def test_deleting_the_same_key_twice_yields_one_entry(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        # The dataserver keys this table on (library, type, key), so a repeat
        # moves the existing row forward instead of adding a second one.
        await make_item(session, library, key="AAAA2345")
        await client.delete("/users/1/items/AAAA2345", headers=VERSIONED)

        await make_item(session, library, key="AAAA2345")
        latest = (await client.get("/users/1/items", headers=AUTH)).headers["Last-Modified-Version"]
        await client.delete(
            "/users/1/items/AAAA2345",
            headers=AUTH | {"If-Unmodified-Since-Version": latest},
        )

        body = (await client.get("/users/1/deleted?since=10", headers=AUTH)).json()

        assert body["items"] == ["AAAA2345"]
