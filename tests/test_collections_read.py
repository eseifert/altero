"""Reading collections, saved searches and tags."""

from datetime import datetime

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


@pytest.fixture
async def library(session: AsyncSession) -> Library:
    await make_user(session, user_id=1)
    await make_api_key(session, key=KEY, user_id=1)
    library = await get_library(session, LibraryType.USER, 1)
    library.version = 10
    await session.commit()
    return library


class TestCollections:
    async def test_collections_are_returned_in_the_envelope(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_collection(session, library, key="COLL2345", name="Fiction")

        (body,) = (await client.get("/users/1/collections", headers=AUTH)).json()

        assert body["key"] == "COLL2345"
        assert body["data"]["name"] == "Fiction"
        assert body["data"]["parentCollection"] is False
        assert body["meta"] == {"numCollections": 0, "numItems": 0}
        assert body["links"]["self"]["href"].endswith("/users/1/collections/COLL2345")

    async def test_a_nested_collection_names_its_parent(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        parent = await make_collection(session, library, key="AAAA2345", name="Parent")
        await make_collection(session, library, key="BBBB2345", name="Child", parent=parent)

        body = (await client.get("/users/1/collections/BBBB2345", headers=AUTH)).json()

        assert body["data"]["parentCollection"] == "AAAA2345"
        assert body["links"]["up"]["href"].endswith("/collections/AAAA2345")

    async def test_top_excludes_nested_collections(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        parent = await make_collection(session, library, key="AAAA2345")
        await make_collection(session, library, key="BBBB2345", parent=parent)

        top = (await client.get("/users/1/collections/top", headers=AUTH)).json()

        assert [c["key"] for c in top] == ["AAAA2345"]

    async def test_subcollections_are_listed(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        parent = await make_collection(session, library, key="AAAA2345")
        await make_collection(session, library, key="BBBB2345", parent=parent)

        body = (await client.get("/users/1/collections/AAAA2345/collections", headers=AUTH)).json()

        assert [c["key"] for c in body] == ["BBBB2345"]

    async def test_counts_are_reported(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        item = await make_item(session, library, key="ITEM2345")
        parent = await make_collection(session, library, key="AAAA2345", items=[item])
        await make_collection(session, library, key="BBBB2345", parent=parent)

        body = (await client.get("/users/1/collections/AAAA2345", headers=AUTH)).json()

        assert body["meta"] == {"numCollections": 1, "numItems": 1}

    async def test_trashed_and_child_items_are_not_counted(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        kept = await make_item(session, library)
        trashed = await make_item(session, library, deleted=True)
        child = await make_item(session, library, item_type="note", parent=kept)
        await make_collection(session, library, key="AAAA2345", items=[kept, trashed, child])

        body = (await client.get("/users/1/collections/AAAA2345", headers=AUTH)).json()

        assert body["meta"]["numItems"] == 1

    @pytest.mark.parametrize("kind", ["collections", "searches"])
    async def test_the_last_modified_come_first_by_default(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library, kind: str
    ) -> None:
        """Upstream's default sort is `dateModified`, descending, for every listing."""
        make = make_collection if kind == "collections" else make_search
        await make(session, library, key="AAAA2345", name="Apple", version=3)
        await make(session, library, key="BBBB2345", name="Zebra", version=7)
        await make(session, library, key="CCCC2345", name="Mango", version=5)

        listed = (await client.get(f"/users/1/{kind}", headers=AUTH)).json()
        by_title = (await client.get(f"/users/1/{kind}?sort=title", headers=AUTH)).json()

        assert [c["data"]["name"] for c in listed] == ["Zebra", "Mango", "Apple"]
        assert [c["data"]["name"] for c in by_title] == ["Apple", "Mango", "Zebra"]

    @pytest.mark.parametrize("kind", ["collections", "searches"])
    async def test_sorting_by_date_added_goes_by_when_each_was_added(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library, kind: str
    ) -> None:
        """What an Atom feed of them is sorted by when no sort is asked for."""
        make = make_collection if kind == "collections" else make_search
        for key, name, day in [
            ("ZZZZ2345", "Old", 1),
            ("AAAA2345", "New", 3),
            ("MMMM2345", "Mid", 2),
        ]:
            added = await make(session, library, key=key, name=name)
            added.date_added = datetime(2026, 1, day)
        await session.commit()

        listed = (await client.get(f"/users/1/{kind}?sort=dateAdded", headers=AUTH)).json()

        assert [c["data"]["name"] for c in listed] == ["New", "Mid", "Old"]

    async def test_an_unknown_collection_is_a_404(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        response = await client.get("/users/1/collections/ZZZZ2345", headers=AUTH)

        assert response.status_code == 404

    async def test_format_keys_is_supported(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_collection(session, library, key="COLL2345")

        response = await client.get("/users/1/collections?format=keys", headers=AUTH)

        assert response.text == "COLL2345"

    async def test_since_filters_collections(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_collection(session, library, key="AAAA2345", version=3)
        await make_collection(session, library, key="BBBB2345", version=8)

        body = (await client.get("/users/1/collections?since=5", headers=AUTH)).json()

        assert [c["key"] for c in body] == ["BBBB2345"]

    @pytest.mark.parametrize(
        ("path", "expected"),
        [
            ("collections?q=whal", {"AAAA2345", "BBBB2345"}),
            ("collections/top?q=whal", {"AAAA2345"}),
            ("collections/CCCC2345/collections?q=whal", {"BBBB2345"}),
        ],
    )
    async def test_q_finds_collections_by_name(
        self,
        client: httpx2.AsyncClient,
        session: AsyncSession,
        library: Library,
        path: str,
        expected: set[str],
    ) -> None:
        parent = await make_collection(session, library, key="CCCC2345", name="Fish")
        await make_collection(session, library, key="AAAA2345", name="Whales")
        await make_collection(session, library, key="BBBB2345", name="On whaling", parent=parent)

        response = await client.get(f"/users/1/{path}", headers=AUTH)

        assert {entry["key"] for entry in response.json()} == expected
        assert response.headers["Total-Results"] == str(len(expected))


class TestSearches:
    async def test_searches_are_returned_with_their_conditions(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_search(
            session,
            library,
            key="SRCH2345",
            name="Recent",
            conditions=[("title", "contains", "whale")],
        )

        (body,) = (await client.get("/users/1/searches", headers=AUTH)).json()

        assert body["key"] == "SRCH2345"
        assert body["data"]["name"] == "Recent"
        assert body["data"]["conditions"] == [
            {"condition": "title", "operator": "contains", "value": "whale"}
        ]

    async def test_a_search_is_returned_by_key(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_search(session, library, key="SRCH2345", name="Recent")

        response = await client.get("/users/1/searches/SRCH2345", headers=AUTH)

        assert response.status_code == 200
        assert response.json()["data"]["name"] == "Recent"

    async def test_an_unknown_search_is_a_404(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        assert (await client.get("/users/1/searches/ZZZZ2345", headers=AUTH)).status_code == 404


class TestTags:
    @pytest.mark.parametrize("path", ["/tags", "/tags?includeTrashed=0", "/tags/shared"])
    async def test_library_tag_counts_include_trashed_items(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library, path: str
    ) -> None:
        """Keep dataserver#51: library tags count all linked items."""
        live = await make_item(session, library, key="AAAA2345")
        trashed = await make_item(session, library, key="BBBB2345", deleted=True)
        for item in (live, trashed):
            await tag_item(session, library, item, "shared")
        await tag_item(session, library, trashed, "trash-only")

        response = await client.get(f"/users/1{path}", headers=AUTH)

        assert response.status_code == 200
        if path == "/tags/shared":
            assert response.json()[0]["meta"]["numItems"] == 2
        else:
            assert {tag["tag"]: tag["meta"]["numItems"] for tag in response.json()} == {
                "shared": 2,
                "trash-only": 1,
            }

    async def test_tags_are_returned_with_their_counts(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        one = await make_item(session, library, key="AAAA2345")
        two = await make_item(session, library, key="BBBB2345")
        await tag_item(session, library, one, "fiction")
        await tag_item(session, library, two, "fiction")

        (body,) = (await client.get("/users/1/tags", headers=AUTH)).json()

        assert body["tag"] == "fiction"
        assert body["meta"] == {"type": 0, "numItems": 2}

    async def test_automatic_tags_report_their_type(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        item = await make_item(session, library, key="AAAA2345")
        await tag_item(session, library, item, "auto", tag_type=1)

        (body,) = (await client.get("/users/1/tags", headers=AUTH)).json()

        assert body["meta"]["type"] == 1

    @pytest.mark.parametrize(
        ("path", "expected"),
        [
            ("/tags?tagType=0", ["manual"]),
            ("/tags?tagType=99999999999999999999", []),
            ("/tags?tagType=-99999999999999999999", ["auto", "manual"]),
            ("/tags?tagType=1", ["auto"]),
            ("/tags?tagType=-1", ["manual"]),
            ("/tags?tagType=0%20||%201", ["auto", "manual"]),
            ("/tags?tagType=0&tagType=1", ["auto", "manual"]),
            ("/items/AAAA2345/tags?tagType=1", ["auto"]),
            ("/items/tags?tagType=0", ["manual"]),
        ],
    )
    async def test_tag_type_narrows_a_tag_listing(
        self,
        client: httpx2.AsyncClient,
        session: AsyncSession,
        library: Library,
        path: str,
        expected: list[str],
    ) -> None:
        """Upstream's `Zotero_Tags::search`: values `||`-joined or repeated, `-` negates."""
        item = await make_item(session, library, key="AAAA2345")
        await tag_item(session, library, item, "manual")
        await tag_item(session, library, item, "auto", tag_type=1)

        response = await client.get(f"/users/1{path}", headers=AUTH)

        assert response.status_code == 200, response.text
        assert sorted(tag["tag"] for tag in response.json()) == expected

    async def test_a_tag_is_returned_by_name(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        item = await make_item(session, library, key="AAAA2345")
        await tag_item(session, library, item, "fiction")

        response = await client.get("/users/1/tags/fiction", headers=AUTH)

        assert response.status_code == 200
        assert [tag["tag"] for tag in response.json()] == ["fiction"]

    async def test_a_name_is_every_tag_of_that_name(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """Upstream answers with a listing: a manual and an automatic tag may
        share a name, and each is its own tag."""
        one = await make_item(session, library, key="AAAA2345")
        two = await make_item(session, library, key="BBBB2345")
        await tag_item(session, library, one, "fiction")
        await tag_item(session, library, two, "fiction", tag_type=1)
        await tag_item(session, library, two, "Fiction")

        response = await client.get("/users/1/tags/fiction", headers=AUTH)

        assert sorted((tag["tag"], tag["meta"]["type"]) for tag in response.json()) == [
            ("fiction", 0),
            ("fiction", 1),
        ]
        assert response.headers["Total-Results"] == "2"

    @pytest.mark.parametrize(
        ("name", "path"),
        [
            ("science fiction", "science%20fiction"),
            ("science fiction", "science+fiction"),
            ("c++", "c%2B%2B"),
            ("fact/fiction", "fact%2Ffiction"),
            ("fact/fiction", "fact/fiction"),
            ("100%25", "100%2525"),
        ],
    )
    async def test_a_name_is_read_as_upstream_encodes_it(
        self,
        client: httpx2.AsyncClient,
        session: AsyncSession,
        library: Library,
        name: str,
        path: str,
    ) -> None:
        item = await make_item(session, library, key="AAAA2345")
        await tag_item(session, library, item, name)

        response = await client.get(f"/users/1/tags/{path}", headers=AUTH)

        assert response.status_code == 200, response.text
        (tag,) = response.json()
        assert tag["tag"] == name
        # The address the server gives for the tag leads back to it.
        again = await client.get(tag["links"]["self"]["href"], headers=AUTH)
        assert [found["tag"] for found in again.json()] == [name]

    async def test_an_unknown_tag_is_a_404(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        assert (await client.get("/users/1/tags/nope", headers=AUTH)).status_code == 404

    async def test_tags_of_one_item_are_listed(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        one = await make_item(session, library, key="AAAA2345")
        two = await make_item(session, library, key="BBBB2345")
        await tag_item(session, library, one, "fiction")
        await tag_item(session, library, two, "history")

        body = (await client.get("/users/1/items/AAAA2345/tags", headers=AUTH)).json()

        assert [t["tag"] for t in body] == ["fiction"]

    async def test_a_quick_search_filters_tag_names(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        item = await make_item(session, library, key="AAAA2345")
        await tag_item(session, library, item, "fiction")
        await tag_item(session, library, item, "history")

        contains = (await client.get("/users/1/tags?q=ist", headers=AUTH)).json()
        starts = (await client.get("/users/1/tags?q=ist&qmode=startsWith", headers=AUTH)).json()

        assert [t["tag"] for t in contains] == ["history"]
        assert starts == []

    async def test_tags_can_be_sorted_by_item_count(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        one = await make_item(session, library, key="AAAA2345")
        two = await make_item(session, library, key="BBBB2345")
        await tag_item(session, library, one, "rare")
        await tag_item(session, library, one, "common")
        await tag_item(session, library, two, "common")

        body = (await client.get("/users/1/tags?sort=numItems&direction=desc", headers=AUTH)).json()

        assert [t["tag"] for t in body] == ["common", "rare"]

    async def test_an_item_carries_its_tags_and_collections(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        item = await make_item(session, library, key="AAAA2345")
        await tag_item(session, library, item, "fiction")
        await tag_item(session, library, item, "auto", tag_type=1)
        await make_collection(session, library, key="COLL2345", items=[item])

        body = (await client.get("/users/1/items/AAAA2345", headers=AUTH)).json()

        assert body["data"]["tags"] == [{"tag": "auto", "type": 1}, {"tag": "fiction"}]
        assert body["data"]["collections"] == ["COLL2345"]


class TestTagsByName:
    async def test_tag_names_them(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """Upstream's ``tag=a || b`` on a tag listing: those names, exactly."""
        item = await make_item(session, library, key="AAAA2345")
        for name in ("a", "b", "c", "A"):
            await tag_item(session, library, item, name)

        response = await client.get("/users/1/tags?tag=a || b", headers=AUTH)
        scoped = await client.get("/users/1/items/tags?tag=a", headers=AUTH)

        assert sorted(t["tag"] for t in response.json()) == ["a", "b"]
        assert [t["tag"] for t in scoped.json()] == ["a"]

    async def test_tag_may_not_be_repeated(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        response = await client.get("/users/1/tags?tag=a&tag=b", headers=AUTH)

        assert response.status_code == 400
        assert response.text == "Cannot specify 'tag' more than once"


class TestScopedTags:
    """Tags can be listed against any of the item scopes."""

    async def test_tags_of_a_collection_are_listed(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        inside = await make_item(session, library, key="AAAA2345")
        outside = await make_item(session, library, key="BBBB2345")
        await tag_item(session, library, inside, "inside")
        await tag_item(session, library, outside, "outside")
        await make_collection(session, library, key="COLL2345", items=[inside])

        body = (await client.get("/users/1/collections/COLL2345/tags", headers=AUTH)).json()

        assert [t["tag"] for t in body] == ["inside"]

    async def test_tags_of_a_collections_items_are_listed(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        inside = await make_item(session, library, key="AAAA2345")
        await tag_item(session, library, inside, "inside")
        await make_collection(session, library, key="COLL2345", items=[inside])

        body = (await client.get("/users/1/collections/COLL2345/items/tags", headers=AUTH)).json()

        assert [t["tag"] for t in body] == ["inside"]

    async def test_top_level_tags_exclude_child_items(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        parent = await make_item(session, library, key="AAAA2345")
        child = await make_item(session, library, key="BBBB2345", item_type="note", parent=parent)
        await tag_item(session, library, parent, "onparent")
        await tag_item(session, library, child, "onchild")

        top = (await client.get("/users/1/items/top/tags", headers=AUTH)).json()
        every = (await client.get("/users/1/items/tags", headers=AUTH)).json()

        assert [t["tag"] for t in top] == ["onparent"]
        assert sorted(t["tag"] for t in every) == ["onchild", "onparent"]

    async def test_trash_tags_cover_only_trashed_items(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        live = await make_item(session, library, key="AAAA2345")
        trashed = await make_item(session, library, key="BBBB2345", deleted=True)
        await tag_item(session, library, live, "live")
        await tag_item(session, library, trashed, "gone")

        body = (await client.get("/users/1/items/trash/tags", headers=AUTH)).json()

        assert [t["tag"] for t in body] == ["gone"]

    async def test_top_and_trash_are_not_read_as_item_keys(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        # `/items/top/tags` must not be routed as item key "top".
        for scope in ("top", "trash"):
            response = await client.get(f"/users/1/items/{scope}/tags", headers=AUTH)
            assert response.status_code == 200, scope

    async def test_items_are_chosen_by_their_own_parameters(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """Upstream's tag.test.js: ``itemQ``, ``itemQMode`` and ``itemTag``
        choose the items; ``q`` and ``tag`` choose among their tags."""
        foo = await make_item(session, library, key="AAAA2345", fields={"title": "Foo"})
        bar = await make_item(session, library, key="BBBB2345", fields={"title": "Bar"})
        for name in ("a", "c", "g"):
            await tag_item(session, library, foo, name)
        for name in ("b", "d"):
            await tag_item(session, library, bar, name)

        async def tags(query: str) -> list[str]:
            response = await client.get(f"/users/1/items/tags?{query}", headers=AUTH)
            assert response.status_code == 200, response.text
            return sorted(t["tag"] for t in response.json())

        assert await tags("itemQ=foo") == ["a", "c", "g"]
        assert await tags("itemQ=ba&itemQMode=titleCreatorYear") == ["b", "d"]
        assert await tags("itemTag=a&itemTag=g") == ["a", "c", "g"]
        assert await tags("itemTag=a&itemTag=d") == []
        assert await tags("q=foo") == []

    async def test_a_scoped_listing_counts_only_its_items(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        one = await make_item(session, library, key="AAAA2345")
        two = await make_item(session, library, key="BBBB2345")
        await tag_item(session, library, one, "shared")
        await tag_item(session, library, two, "shared")
        await make_collection(session, library, key="COLL2345", items=[one])

        body = (await client.get("/users/1/collections/COLL2345/tags", headers=AUTH)).json()

        assert [t["tag"] for t in body] == ["shared"]
        assert body[0]["meta"]["numItems"] == 1


class TestDownloadingByKey:
    """`collectionKey` and `searchKey` filter, as `itemKey` does.

    `Zotero_Collections::search` and `Zotero_Searches::search` both add
    `AND key IN (...)` for them. altero parsed neither on a read, so a client
    asking for the three collections it needed was answered with a page of
    whatever the library held -- which looks right until the library holds more
    than one page.
    """

    async def test_collections_are_filtered_by_key(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_collection(session, library, key="AAAA2345", name="One")
        await make_collection(session, library, key="BBBB2345", name="Two")
        await make_collection(session, library, key="CCCC2345", name="Three")
        await session.commit()

        body = (
            await client.get("/users/1/collections?collectionKey=AAAA2345,CCCC2345", headers=AUTH)
        ).json()

        assert sorted(entry["key"] for entry in body) == ["AAAA2345", "CCCC2345"]

    async def test_searches_are_filtered_by_key(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        for key in ("AAAA2345", "BBBB2345", "CCCC2345"):
            await make_search(
                session, library, key=key, name=key, conditions=[("title", "contains", "x")]
            )
        await session.commit()

        body = (await client.get("/users/1/searches?searchKey=BBBB2345", headers=AUTH)).json()

        assert [entry["key"] for entry in body] == ["BBBB2345"]

    async def test_a_batch_of_collections_is_not_cut_to_a_page(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        alphabet = "23456789ABCDEFGHIJKLMNPQRSTUVWXYZ"
        keys = [f"CCCC{alphabet[n // 33]}{alphabet[n % 33]}ZZ" for n in range(40)]
        for key in keys:
            await make_collection(session, library, key=key, name=key)
        await session.commit()

        body = (
            await client.get(f"/users/1/collections?collectionKey={','.join(keys)}", headers=AUTH)
        ).json()

        assert len(body) == 40

    async def test_an_unknown_key_simply_matches_nothing(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_collection(session, library, key="AAAA2345", name="One")
        await session.commit()

        body = (
            await client.get("/users/1/collections?collectionKey=AAAA2345,ZZZZ2345", headers=AUTH)
        ).json()

        assert [entry["key"] for entry in body] == ["AAAA2345"]
