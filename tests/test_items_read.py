"""Reading items."""

import threading
from datetime import datetime
from typing import Any

import httpx2
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from altero.models import Library, LibraryType
from altero.services import items as items_service
from altero.services.auth import get_library
from tests.factories import make_api_key, make_collection, make_item, make_user, tag_item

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


class TestListing:
    @pytest.mark.parametrize(
        "item_type", ["book", "journalArticle", "note", "attachment", "annotation"]
    )
    async def test_empty_creators_are_explicit_only_on_regular_items(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library, item_type: str
    ) -> None:
        await make_item(session, library, item_type=item_type)
        (entry,) = (await client.get("/users/1/items", headers=AUTH)).json()
        if item_type in {"book", "journalArticle"}:
            assert entry["data"].get("creators") == []
        else:
            assert "creators" not in entry["data"]

    async def test_an_empty_library_returns_an_empty_list(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        response = await client.get("/users/1/items", headers=AUTH)

        assert response.status_code == 200
        assert response.json() == []
        assert response.headers["Total-Results"] == "0"
        assert response.headers["Last-Modified-Version"] == "10"

    async def test_items_are_returned_in_the_envelope(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(
            session,
            library,
            key="AAAA2345",
            fields={"title": "Moby-Dick", "date": "1851-11-14"},
            creators=[("author", "Herman", "Melville")],
        )

        (body,) = (await client.get("/users/1/items", headers=AUTH)).json()

        assert body["key"] == "AAAA2345"
        assert body["version"] == 1
        assert body["library"]["type"] == "user"
        assert body["library"]["id"] == 1
        assert body["links"]["self"]["href"].endswith("/users/1/items/AAAA2345")
        assert body["meta"]["creatorSummary"] == "Melville"
        assert body["meta"]["parsedDate"] == "1851-11-14"
        assert body["meta"]["numChildren"] == 0
        assert body["data"]["itemType"] == "book"
        assert body["data"]["title"] == "Moby-Dick"
        assert body["data"]["creators"] == [
            {"creatorType": "author", "firstName": "Herman", "lastName": "Melville"}
        ]
        assert body["data"]["tags"] == []
        assert body["data"]["collections"] == []
        assert body["data"]["relations"] == {}
        assert body["data"]["dateAdded"].endswith("Z")

    async def test_trashed_items_are_hidden_by_default(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345")
        await make_item(session, library, key="BBBB2345", deleted=True)

        keys = [i["key"] for i in (await client.get("/users/1/items", headers=AUTH)).json()]

        assert keys == ["AAAA2345"]

    async def test_include_trashed_brings_them_back(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345")
        await make_item(session, library, key="BBBB2345", deleted=True)

        body = (await client.get("/users/1/items?includeTrashed=1", headers=AUTH)).json()

        assert len(body) == 2

    async def test_the_trash_lists_only_trashed_items(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345")
        await make_item(session, library, key="BBBB2345", deleted=True)

        body = (await client.get("/users/1/items/trash", headers=AUTH)).json()

        assert [i["key"] for i in body] == ["BBBB2345"]
        assert body[0]["data"]["deleted"] == 1

    async def test_top_excludes_child_items(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        parent = await make_item(session, library, key="AAAA2345")
        await make_item(session, library, key="BBBB2345", item_type="note", parent=parent)

        top = (await client.get("/users/1/items/top", headers=AUTH)).json()
        every = (await client.get("/users/1/items", headers=AUTH)).json()

        assert [i["key"] for i in top] == ["AAAA2345"]
        assert len(every) == 2

    async def test_children_lists_an_items_children(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        parent = await make_item(session, library, key="AAAA2345")
        await make_item(session, library, key="BBBB2345", item_type="note", parent=parent)

        body = (await client.get("/users/1/items/AAAA2345/children", headers=AUTH)).json()

        assert [i["key"] for i in body] == ["BBBB2345"]
        assert body[0]["data"]["parentItem"] == "AAAA2345"
        assert body[0]["links"]["up"]["href"].endswith("/items/AAAA2345")

    async def test_num_children_is_reported(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        parent = await make_item(session, library, key="AAAA2345")
        await make_item(session, library, key="BBBB2345", item_type="note", parent=parent)

        body = (await client.get("/users/1/items/AAAA2345", headers=AUTH)).json()

        assert body["meta"]["numChildren"] == 1


class TestSingleItem:
    async def test_an_item_is_returned_by_key(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345", fields={"title": "T"})

        response = await client.get("/users/1/items/AAAA2345", headers=AUTH)

        assert response.status_code == 200
        assert response.json()["data"]["title"] == "T"
        # The item's own version, not the library's 10.
        assert response.headers["Last-Modified-Version"] == "1"

    async def test_an_unknown_key_is_a_404(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        assert (await client.get("/users/1/items/ZZZZ2345", headers=AUTH)).status_code == 404

    async def test_reading_requires_authorisation(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        assert (await client.get("/users/1/items")).status_code == 403


class TestFormats:
    async def test_format_keys_returns_one_key_per_line(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345")
        await make_item(session, library, key="BBBB2345")

        response = await client.get("/users/1/items?format=keys&sort=title", headers=AUTH)

        assert response.headers["content-type"].startswith("text/plain")
        assert sorted(response.text.split("\n")) == ["AAAA2345", "BBBB2345"]

    async def test_format_versions_maps_keys_to_versions(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345", version=7)

        response = await client.get("/users/1/items?format=versions", headers=AUTH)

        assert response.json() == {"AAAA2345": 7}

    async def test_an_unknown_format_is_rejected(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        response = await client.get("/users/1/items?format=nope", headers=AUTH)

        assert response.status_code == 400


class TestFiltering:
    async def test_item_key_selects_specific_items(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345")
        await make_item(session, library, key="BBBB2345")
        await make_item(session, library, key="CCCC2345")

        body = (await client.get("/users/1/items?itemKey=AAAA2345,CCCC2345", headers=AUTH)).json()

        assert sorted(i["key"] for i in body) == ["AAAA2345", "CCCC2345"]

    async def test_a_long_list_of_keys_is_not_rejected(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        """Upstream never counts them.

        `Zotero_API::parseQueryParams` splits the value, drops the malformed
        keys with a log line, and pages whatever is left. altero used to refuse
        anything over fifty, which is half of what the desktop client sends.
        """
        keys = ",".join(f"AAAA{n:02d}ZZ" for n in range(51))

        response = await client.get(f"/users/1/items?itemKey={keys}", headers=AUTH)

        assert response.status_code == 200

    async def test_many_tag_alternatives_are_one_filter(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """A clause per tag nested past SQLite's depth limit of 1000."""
        whale = await make_item(session, library, key="AAAA2345")
        await make_item(session, library, key="BBBB2345")
        await tag_item(session, library, whale, "t1199")

        tags = " || ".join(f"t{index}" for index in range(1200))
        response = await client.get("/users/1/items", params={"tag": tags}, headers=AUTH)

        assert response.status_code == 200, response.text
        assert [entry["key"] for entry in response.json()] == ["AAAA2345"]

    async def test_many_repeated_tags_are_one_filter(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """Each repeated tag was a subquery: SQLite refused a thousand, and
        PostgreSQL took half a minute to plan two hundred."""
        everything = await make_item(session, library, key="AAAA2345")
        some = await make_item(session, library, key="BBBB2345")
        names = [f"t{index}" for index in range(1200)]
        for name in names:
            await tag_item(session, library, everything, name)
        await tag_item(session, library, some, "t0")

        response = await client.get(
            "/users/1/items", params=[("tag", name) for name in names], headers=AUTH
        )
        negated = await client.get(
            "/users/1/items",
            params=[("tag", "t0"), *(("tag", f"-n{index}") for index in range(1200))],
            headers=AUTH,
        )

        assert response.status_code == 200, response.text
        assert [entry["key"] for entry in response.json()] == ["AAAA2345"]
        assert negated.status_code == 200, negated.text
        assert sorted(entry["key"] for entry in negated.json()) == ["AAAA2345", "BBBB2345"]

    @pytest.mark.parametrize("subqueries", [0, 8], ids=["looked-up", "subqueries"])
    async def test_both_ways_of_filtering_by_tag_agree(
        self,
        client: httpx2.AsyncClient,
        session: AsyncSession,
        library: Library,
        monkeypatch: pytest.MonkeyPatch,
        subqueries: int,
    ) -> None:
        """Many tags are looked up first; the answer must not change with it."""
        monkeypatch.setattr(items_service, "SUBQUERY_TAG_EXPRESSIONS", subqueries)
        tagged = {
            "AAAA2345": ["a", "b", "x"],
            "BBBB2345": ["a", "c"],
            "CCCC2345": ["b", "c"],
            "DDDD2345": ["a", "b", "c"],
            "EEEE2345": [],
        }
        for key, names in tagged.items():
            item = await make_item(session, library, key=key)
            for name in names:
                await tag_item(session, library, item, name)

        async def keys(*tags: str) -> list[str]:
            response = await client.get(
                "/users/1/items", params=[("tag", tag) for tag in tags], headers=AUTH
            )
            assert response.status_code == 200, response.text
            return sorted(entry["key"] for entry in response.json())

        assert await keys("a || b", "b || c") == ["AAAA2345", "BBBB2345", "CCCC2345", "DDDD2345"]
        assert await keys("a", "b", "-x") == ["DDDD2345"]
        assert await keys("-a || x") == ["CCCC2345", "EEEE2345"]
        assert await keys("a", "-c", "nowhere || b") == ["AAAA2345"]
        assert await keys("nowhere") == []

    async def test_many_item_type_alternatives_are_one_filter(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345", item_type="book")
        await make_item(session, library, key="BBBB2345", item_type="journalArticle")

        types = " || ".join(["book"] * 1200)
        response = await client.get("/users/1/items", params={"itemType": types}, headers=AUTH)
        negated = await client.get("/users/1/items", params={"itemType": f"-{types}"}, headers=AUTH)

        assert response.status_code == 200, response.text
        assert [entry["key"] for entry in response.json()] == ["AAAA2345"]
        assert [entry["key"] for entry in negated.json()] == ["BBBB2345"]

    async def test_a_malformed_key_matches_nothing_rather_than_failing(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """`array_filter` with a log line, not an error: a key that cannot name
        an object here would not have matched one anyway."""
        await make_item(session, library, key="AAAA2345")

        response = await client.get("/users/1/items?itemKey=AAAA2345,not-a-key,,", headers=AUTH)

        assert response.status_code == 200
        assert [entry["key"] for entry in response.json()] == ["AAAA2345"]

    async def test_item_type_filters(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345", item_type="book")
        await make_item(session, library, key="BBBB2345", item_type="journalArticle")

        body = (await client.get("/users/1/items?itemType=book", headers=AUTH)).json()

        assert [i["key"] for i in body] == ["AAAA2345"]

    async def test_item_type_accepts_alternatives(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345", item_type="book")
        await make_item(session, library, key="BBBB2345", item_type="journalArticle")
        await make_item(session, library, key="CCCC2345", item_type="thesis")

        body = (
            await client.get("/users/1/items?itemType=book || journalArticle", headers=AUTH)
        ).json()

        assert sorted(i["key"] for i in body) == ["AAAA2345", "BBBB2345"]

    async def test_item_type_negation(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345", item_type="book")
        await make_item(session, library, key="BBBB2345", item_type="note")

        body = (await client.get("/users/1/items?itemType=-note", headers=AUTH)).json()

        assert [i["key"] for i in body] == ["AAAA2345"]

    async def test_tag_filters(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        one = await make_item(session, library, key="AAAA2345")
        await make_item(session, library, key="BBBB2345")
        await tag_item(session, library, one, "fiction")

        body = (await client.get("/users/1/items?tag=fiction", headers=AUTH)).json()

        assert [i["key"] for i in body] == ["AAAA2345"]

    async def test_repeated_tags_are_combined_with_and(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        both = await make_item(session, library, key="AAAA2345")
        one = await make_item(session, library, key="BBBB2345")
        await tag_item(session, library, both, "fiction")
        await tag_item(session, library, both, "classic")
        await tag_item(session, library, one, "fiction")

        body = (await client.get("/users/1/items?tag=fiction&tag=classic", headers=AUTH)).json()

        assert [i["key"] for i in body] == ["AAAA2345"]

    async def test_tag_alternatives_are_combined_with_or(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        one = await make_item(session, library, key="AAAA2345")
        two = await make_item(session, library, key="BBBB2345")
        await make_item(session, library, key="CCCC2345")
        await tag_item(session, library, one, "fiction")
        await tag_item(session, library, two, "classic")

        body = (await client.get("/users/1/items?tag=fiction || classic", headers=AUTH)).json()

        assert sorted(i["key"] for i in body) == ["AAAA2345", "BBBB2345"]

    async def test_quick_search_matches_title_and_creator(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345", fields={"title": "Moby-Dick"})
        await make_item(
            session,
            library,
            key="BBBB2345",
            fields={"title": "Other"},
            creators=[("author", "Herman", "Melville")],
        )
        await make_item(session, library, key="CCCC2345", fields={"title": "Unrelated"})

        moby = (await client.get("/users/1/items?q=moby", headers=AUTH)).json()
        melville = (await client.get("/users/1/items?q=melville", headers=AUTH)).json()

        assert [i["key"] for i in moby] == ["AAAA2345"]
        assert [i["key"] for i in melville] == ["BBBB2345"]

    async def test_quick_search_everything_reaches_other_fields(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(
            session, library, key="AAAA2345", fields={"title": "T", "publisher": "Harper"}
        )

        default = (await client.get("/users/1/items?q=harper", headers=AUTH)).json()
        everything = (
            await client.get("/users/1/items?q=harper&qmode=everything", headers=AUTH)
        ).json()

        assert default == []
        assert [i["key"] for i in everything] == ["AAAA2345"]

    async def test_since_returns_only_newer_objects(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345", version=3)
        await make_item(session, library, key="BBBB2345", version=8)

        body = (await client.get("/users/1/items?since=5", headers=AUTH)).json()

        assert [i["key"] for i in body] == ["BBBB2345"]


class TestSortingAndPaging:
    async def test_sorting_by_title(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345", fields={"title": "Zebra"})
        await make_item(session, library, key="BBBB2345", fields={"title": "Apple"})

        body = (await client.get("/users/1/items?sort=title", headers=AUTH)).json()

        assert [i["data"]["title"] for i in body] == ["Apple", "Zebra"]

    async def test_sorting_direction_can_be_reversed(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345", fields={"title": "Zebra"})
        await make_item(session, library, key="BBBB2345", fields={"title": "Apple"})

        body = (await client.get("/users/1/items?sort=title&direction=desc", headers=AUTH)).json()

        assert [i["data"]["title"] for i in body] == ["Zebra", "Apple"]

    async def test_sorting_by_server_date_modified(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """The server's own timestamp, not a field: it was once sorted by key alone."""
        newer = await make_item(session, library, key="AAAA2345")
        older = await make_item(session, library, key="BBBB2345")
        newer.server_date_modified = datetime(2026, 5, 1)
        older.server_date_modified = datetime(2026, 1, 1)
        await session.commit()

        ascending = await client.get("/users/1/items?sort=serverDateModified", headers=AUTH)
        descending = await client.get(
            "/users/1/items?sort=serverDateModified&direction=desc", headers=AUTH
        )

        assert [i["key"] for i in ascending.json()] == ["BBBB2345", "AAAA2345"]
        assert [i["key"] for i in descending.json()] == ["AAAA2345", "BBBB2345"]

    @pytest.mark.parametrize("sort", ["creator", "publisher"])
    async def test_empty_values_follow_the_others_in_the_sort_direction(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library, sort: str
    ) -> None:
        """Upstream sorts empty values last ascending and first descending,
        and breaks ties by version and then by id, in the same direction."""
        for key, version, name in [
            ("AAAA2345", 2, ""),
            ("BBBB2345", 1, "Beta"),
            ("CCCC2345", 1, ""),
            ("DDDD2345", 3, "Alpha"),
        ]:
            await make_item(
                session,
                library,
                key=key,
                version=version,
                fields={"publisher": name} if name else {},
                creators=[("author", "", name)] if name else [],
            )

        ascending = await client.get(f"/users/1/items?format=keys&sort={sort}", headers=AUTH)
        descending = await client.get(
            f"/users/1/items?format=keys&sort={sort}&direction=desc", headers=AUTH
        )

        assert ascending.text.split() == ["DDDD2345", "BBBB2345", "CCCC2345", "AAAA2345"]
        assert descending.text.split() == ["AAAA2345", "CCCC2345", "BBBB2345", "DDDD2345"]

    async def test_dates_sort_by_the_date_they_were_read_as(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        """Upstream stores a date as `strToMultipart` gives it, `2014-05-02 May 2,
        2014`, and sorts by that: by the date read out of it, then by the text.
        One it cannot read is `0000-00-00`, and one not given at all is empty."""
        dates = ["May 2, 2014", "", "2013-12-01", "foo", "1/5/2014", "2014"]
        response = await client.post(
            "/users/1/items",
            headers=AUTH | {"Content-Type": "application/json"},
            json=[{"itemType": "book", "title": date, "date": date} for date in dates],
        )
        successful = response.json()["successful"].values()
        keys = {item["data"]["date"]: item["key"] for item in successful}

        ascending = await client.get(
            "/users/1/items?format=keys&sort=date&direction=asc", headers=AUTH
        )
        descending = await client.get("/users/1/items?format=keys&sort=date", headers=AUTH)

        expected = ["", "foo", "2013-12-01", "2014", "1/5/2014", "May 2, 2014"]
        assert ascending.text.split() == [keys[date] for date in expected]
        assert descending.text.split() == [keys[date] for date in reversed(expected)]

    async def test_an_unknown_sort_field_is_rejected(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        assert (await client.get("/users/1/items?sort=nope", headers=AUTH)).status_code == 400

    async def test_limit_and_start_page_through_results(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        for index in range(5):
            await make_item(
                session, library, key=f"AAAA234{index}", fields={"title": f"Item {index}"}
            )

        response = await client.get("/users/1/items?sort=title&limit=2&start=2", headers=AUTH)

        assert [i["data"]["title"] for i in response.json()] == ["Item 2", "Item 3"]
        assert response.headers["Total-Results"] == "5"

    async def test_the_link_header_describes_the_neighbouring_pages(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        for index in range(5):
            await make_item(
                session, library, key=f"AAAA234{index}", fields={"title": f"Item {index}"}
            )

        link = (
            await client.get("/users/1/items?sort=title&limit=2&start=2", headers=AUTH)
        ).headers["Link"]

        assert 'rel="first"' in link
        assert 'rel="prev"' in link
        assert 'rel="next"' in link
        assert 'rel="last"' in link

    async def test_the_link_header_is_absent_for_a_single_page(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345")

        assert "Link" not in (await client.get("/users/1/items", headers=AUTH)).headers

    async def test_the_link_header_preserves_filters(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        for index in range(5):
            await make_item(session, library, key=f"AAAA234{index}", item_type="book")

        link = (await client.get("/users/1/items?itemType=book&limit=2", headers=AUTH)).headers[
            "Link"
        ]

        assert "itemType=book" in link


class TestConditionalRequests:
    async def test_an_unchanged_library_yields_304(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        response = await client.get(
            "/users/1/items", headers=AUTH | {"If-Modified-Since-Version": "10"}
        )

        assert response.status_code == 304
        assert not response.content

    async def test_an_older_version_yields_the_body(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        response = await client.get(
            "/users/1/items", headers=AUTH | {"If-Modified-Since-Version": "9"}
        )

        assert response.status_code == 200


class TestCollectionScopedItems:
    async def test_items_of_a_collection_are_listed(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        inside = await make_item(session, library, key="AAAA2345")
        await make_item(session, library, key="BBBB2345")
        await make_collection(session, library, key="COLL2345", items=[inside])

        body = (await client.get("/users/1/collections/COLL2345/items", headers=AUTH)).json()

        assert [i["key"] for i in body] == ["AAAA2345"]

    async def test_top_items_of_a_collection_exclude_children(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        parent = await make_item(session, library, key="AAAA2345")
        child = await make_item(session, library, key="BBBB2345", item_type="note", parent=parent)
        await make_collection(session, library, key="COLL2345", items=[parent, child])

        body = (await client.get("/users/1/collections/COLL2345/items/top", headers=AUTH)).json()

        assert [i["key"] for i in body] == ["AAAA2345"]

    async def test_an_unknown_collection_is_a_404(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        response = await client.get("/users/1/collections/ZZZZ2345/items", headers=AUTH)

        assert response.status_code == 404


class TestDownloadingByKey:
    """The client's download path, and the shape it needs.

    Having asked what changed, the client fetches the objects themselves by
    key: `Zotero.Sync.APIClient.downloadObjects` splits the list into batches
    of `MAX_OBJECTS_PER_REQUEST` — **100** — and asks for each batch in one
    request. Two things follow, and altero had neither.

    Upstream accepts any number of keys: `Zotero_API::parseQueryParams` filters
    out invalid ones, logs them, and never counts them. And it *forces* the page
    size for such a request — `$finalParams['limit'] = self::MAX_OBJECT_KEYS`,
    which is 100 — so a client that named a hundred keys is answered with a
    hundred objects rather than the first twenty-five of them.

    A library where fewer than 25 objects have changed hides both. This was
    reported from one where 309 had.
    """

    async def _fill(self, session: AsyncSession, library: Library, count: int) -> list[str]:
        alphabet = "23456789ABCDEFGHIJKLMNPQRSTUVWXYZ"
        keys = [f"AAAA{alphabet[n // 33]}{alphabet[n % 33]}ZZ" for n in range(count)]
        for key in keys:
            await make_item(session, library, key=key, fields={"title": key})
        await session.commit()
        return keys

    async def test_a_hundred_keys_are_accepted(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """What the client sends. altero refused anything over fifty."""
        keys = await self._fill(session, library, 100)

        response = await client.get(f"/users/1/items?itemKey={','.join(keys)}", headers=AUTH)

        assert response.status_code == 200
        assert len(response.json()) == 100

    async def test_more_than_a_hundred_are_not_refused_either(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """Upstream never counts them; it pages. So this answers a full page."""
        keys = await self._fill(session, library, 120)

        response = await client.get(f"/users/1/items?itemKey={','.join(keys)}", headers=AUTH)

        assert response.status_code == 200
        assert len(response.json()) == 100
        assert response.headers["Total-Results"] == "120"

    async def test_a_batch_is_not_cut_to_the_default_page_size(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """The quieter half of the bug: 30 keys answered with 25 objects."""
        keys = await self._fill(session, library, 30)

        body = (await client.get(f"/users/1/items?itemKey={','.join(keys)}", headers=AUTH)).json()

        assert len(body) == 30

    async def test_an_explicit_limit_does_not_shrink_the_batch(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """Upstream assigns the forced limit last, over whatever was asked."""
        keys = await self._fill(session, library, 30)

        body = (
            await client.get(f"/users/1/items?itemKey={','.join(keys)}&limit=5", headers=AUTH)
        ).json()

        assert len(body) == 30

    async def test_the_unpaginated_formats_still_answer_with_everything(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """`versions` has no limit, and forcing one on it would truncate."""
        keys = await self._fill(session, library, 120)

        body = (
            await client.get(
                f"/users/1/items?itemKey={','.join(keys)}&format=versions", headers=AUTH
            )
        ).json()

        assert len(body) == 120


class TestRenderingOffTheEventLoop:
    """A page is turned into its format in a worker thread.

    Fifty items with thousands of creators each took seconds to render, and
    every other request waited while they did.
    """

    @pytest.mark.parametrize(
        "query",
        [
            "format=json",
            "format=atom",
            "format=csljson",
            "format=bib",
            "format=ris",
            "format=mods",
            "format=json&include=data,csljson,ris",
        ],
    )
    async def test_a_listing(
        self,
        client: httpx2.AsyncClient,
        session: AsyncSession,
        library: Library,
        monkeypatch: pytest.MonkeyPatch,
        query: str,
    ) -> None:
        from altero import serializers
        from altero.cite import csljson, exportitem
        from altero.cite import formats as exportformats

        await make_item(session, library, creators=[("author", "Ada", "Lovelace")])
        threads: list[threading.Thread] = []
        for module, name in [
            (serializers, "item"),
            (csljson, "csl_item"),
            (exportitem, "export_item"),
            (exportformats, "render"),
        ]:
            original = getattr(module, name)

            def spy(*args: Any, __original: Any = original, **kwargs: Any) -> Any:
                threads.append(threading.current_thread())
                return __original(*args, **kwargs)

            monkeypatch.setattr(module, name, spy)

        response = await client.get(f"/users/1/items?{query}", headers=AUTH)

        assert response.status_code == 200
        assert threads
        assert threading.current_thread() not in threads


class TestParsedDate:
    """``meta.parsedDate`` is what upstream's ``Zotero_Date::strToDate`` reads."""

    @pytest.mark.parametrize(
        ("written", "parsed"),
        [
            # Upstream's own cases (item.test.js, "should handle date").
            ("Sept 18, 2012", "2012-09-18"),
            ("Sept 2012", "2012-09"),
            ("2012", "2012"),
            ("n.d.", None),
            ("1851-11-14", "1851-11-14"),
            ("14 November 1851", "1851-11-14"),
            ("November 14th, 1851", "1851-11-14"),
            ("Spring 1999", "1999"),
            # Slashes are read month first, as in the en-US locale.
            ("5/2/2014", "2014-05-02"),
            # A month above twelve is taken for the day.
            ("2014-13-05", "2014-05-13"),
            # A year that is not in the text written is not reported.
            ("5/2/14", None),
            ("300 BC", None),
            ("", None),
        ],
    )
    def test_it_reads_the_date_as_upstream_does(self, written: str, parsed: str | None) -> None:
        from altero.services.itemdata import parsed_date

        assert parsed_date(written) == parsed
