"""Behaviours taken from the official dataserver rather than the documentation.

Each of these was read out of https://github.com/zotero/dataserver, because the
prose documentation either omits them or describes them differently. The Zotero
desktop application depends on them, so they are mirrored deliberately.
"""

import logging
from typing import Any

import httpx2
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from altero.models import Library, LibraryType
from altero.query import ITEM_SORT_FIELDS, Direction, Format, parse_list_query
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
WRITES_LOGGER = "altero.services.writes"


@pytest.fixture
async def library(session: AsyncSession) -> Library:
    await make_user(session, user_id=1)
    await make_api_key(session, key=KEY, user_id=1)
    library = await get_library(session, LibraryType.USER, 1)
    library.version = 10
    await session.commit()
    return library


class TestUnfiledIsNotAV3Filter:
    async def test_browser_scope_parameters_do_not_narrow_v3_item_downloads(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        filed = await make_item(session, library, key="AAAA2345")
        loose = await make_item(session, library, key="BBBB2345")
        await make_collection(session, library, key="COLL2345", items=[filed])

        for query in ("scope=unfiled", "unfiled=1"):
            response = await client.get(f"/users/1/items?{query}", headers=AUTH)
            assert response.status_code == 200
            assert {item["key"] for item in response.json()} == {filed.key, loose.key}
        response = await client.get("/users/1/items/unfiled", headers=AUTH)
        assert response.status_code == 404


class TestUnlimitedSyncFormats:
    """``Zotero_API::getLimitMax`` returns 0 for keys and versions.

    A limit of 0 means no maximum, and the default limit for those formats is
    also 0, so both are unpaginated. The desktop client reads the whole of
    ``format=versions`` to work out what changed, so truncating it to 25 would
    quietly break syncing.
    """

    async def test_format_versions_is_not_truncated(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        for index in range(40):
            await make_item(session, library, key=f"AAA{index:05d}")

        body = (await client.get("/users/1/items?format=versions", headers=AUTH)).json()

        assert len(body) == 40

    async def test_format_keys_is_not_truncated(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        for index in range(40):
            await make_item(session, library, key=f"AAA{index:05d}")

        response = await client.get("/users/1/items?format=keys", headers=AUTH)

        assert len(response.text.split("\n")) == 40

    async def test_json_is_still_paginated(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        for index in range(40):
            await make_item(session, library, key=f"AAA{index:05d}")

        assert len((await client.get("/users/1/items", headers=AUTH)).json()) == 25

    async def test_an_unlimited_response_has_no_link_header(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        for index in range(40):
            await make_item(session, library, key=f"AAA{index:05d}")

        response = await client.get("/users/1/items?format=versions", headers=AUTH)

        assert "Link" not in response.headers
        assert response.headers["Total-Results"] == "40"

    async def test_an_explicit_limit_is_still_honoured(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        for index in range(40):
            await make_item(session, library, key=f"AAA{index:05d}")

        body = (await client.get("/users/1/items?format=versions&limit=10", headers=AUTH)).json()

        assert len(body) == 10

    async def test_a_limit_above_one_hundred_is_allowed_for_these_formats(self) -> None:
        query = parse_list_query(
            [("format", "versions"), ("limit", "5000")], sort_fields=ITEM_SORT_FIELDS
        )

        assert query.limit == 5000


class TestNegationCoversTheWholeExpression:
    """``getSearchParamValues`` strips the leading ``-`` before splitting on ``||``."""

    async def test_negated_item_types_exclude_every_alternative(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345", item_type="book")
        await make_item(session, library, key="BBBB2345", item_type="journalArticle")
        await make_item(session, library, key="CCCC2345", item_type="thesis")

        body = (
            await client.get("/users/1/items?itemType=-book || journalArticle", headers=AUTH)
        ).json()

        assert [i["key"] for i in body] == ["CCCC2345"]

    async def test_negated_tags_exclude_every_alternative(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        one = await make_item(session, library, key="AAAA2345")
        two = await make_item(session, library, key="BBBB2345")
        await make_item(session, library, key="CCCC2345")
        await tag_item(session, library, one, "fiction")
        await tag_item(session, library, two, "history")

        body = (await client.get("/users/1/items?tag=-fiction || history", headers=AUTH)).json()

        assert [i["key"] for i in body] == ["CCCC2345"]

    @pytest.mark.parametrize("asked", ["fiction", "FICTION", "-Fiction", "ÉTÉ"])
    async def test_a_tag_is_matched_whatever_its_case(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library, asked: str
    ) -> None:
        """Upstream's tag.test.js: ``tag=B`` finds an item tagged ``b``."""
        tagged = await make_item(session, library, key="AAAA2345")
        await make_item(session, library, key="BBBB2345")
        await tag_item(session, library, tagged, "été" if asked == "ÉTÉ" else "Fiction")

        response = await client.get(f"/users/1/items?format=keys&tag={asked}", headers=AUTH)

        expected = ["BBBB2345"] if asked.startswith("-") else ["AAAA2345"]
        assert response.text.split() == expected

    async def test_many_tags_are_matched_whatever_their_case(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """Past a few parameters the carriers are looked up first, by name."""
        tagged = await make_item(session, library, key="AAAA2345")
        await tag_item(session, library, tagged, "Fiction")

        asked = "&".join(["tag=fiction"] * 10)
        response = await client.get(f"/users/1/items?format=keys&{asked}", headers=AUTH)

        assert response.text.split() == ["AAAA2345"]

    @pytest.mark.parametrize("negation", ["tag=-a", "tag=-nonexistent", "itemType=-book"])
    async def test_a_negation_leaves_annotations_out(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library, negation: str
    ) -> None:
        """Upstream's tag.test.js: an annotation almost never carries tags or
        metadata, so a negation is not taken to ask for one."""
        book = await make_item(session, library, key="AAAA2345")
        await tag_item(session, library, book, "a")
        attachment = await make_item(
            session,
            library,
            key="BBBB2345",
            item_type="attachment",
            parent=book,
            fields={"linkMode": "imported_url", "contentType": "application/pdf"},
        )
        await make_item(
            session,
            library,
            key="CCCC2345",
            item_type="annotation",
            parent=attachment,
            fields={"annotationType": "highlight"},
        )

        response = await client.get(f"/users/1/items?format=keys&{negation}", headers=AUTH)

        assert "BBBB2345" in response.text.split()
        assert "CCCC2345" not in response.text.split()

    async def test_a_bare_double_pipe_is_part_of_the_value(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        item = await make_item(session, library, key="AAAA2345")
        await tag_item(session, library, item, "a||b")

        body = (await client.get("/users/1/items?tag=a||b", headers=AUTH)).json()

        assert [i["key"] for i in body] == ["AAAA2345"]


class TestParameterQuirks:
    async def test_a_direction_passed_as_sort_is_moved_across(self) -> None:
        # sort=asc means "default sort, ascending", not an invalid sort field.
        query = parse_list_query([("sort", "asc")], sort_fields=ITEM_SORT_FIELDS)

        assert query.sort == "dateModified"
        assert query.direction is Direction.ASCENDING

    @pytest.mark.parametrize(
        ("params", "sort", "direction"),
        [
            # `order` is API v2's name for `sort`, still read as `sort` in v3.
            ([("order", "title")], "title", Direction.ASCENDING),
            # ... with the direction it used to be paired with moved across.
            ([("order", "dateAdded"), ("sort", "asc")], "dateAdded", Direction.ASCENDING),
            # A direction given as `order` is a direction, whatever `sort` says.
            ([("sort", "dateAdded"), ("order", "asc")], "dateAdded", Direction.ASCENDING),
        ],
    )
    async def test_order_is_the_deprecated_name_for_sort(
        self, params: list[tuple[str, str]], sort: str, direction: Direction
    ) -> None:
        query = parse_list_query(params, sort_fields=ITEM_SORT_FIELDS)

        assert (query.sort, query.direction) == (sort, direction)

    async def test_newer_is_the_deprecated_name_for_since(self) -> None:
        query = parse_list_query([("newer", "5")], sort_fields=ITEM_SORT_FIELDS)
        assert query.since == 5

        query = parse_list_query([("newer", "5"), ("since", "7")], sort_fields=ITEM_SORT_FIELDS)
        assert query.since == 7

    @pytest.mark.parametrize(
        ("path", "parameter"),
        [("items", "itemKey"), ("collections", "collectionKey"), ("searches", "searchKey")],
    )
    async def test_a_key_list_sort_keeps_the_order_the_keys_were_named_in(
        self,
        client: httpx2.AsyncClient,
        session: AsyncSession,
        library: Library,
        path: str,
        parameter: str,
    ) -> None:
        keys = ["CCCC2345", "AAAA2345", "BBBB2345"]
        for key in keys:
            if path == "items":
                await make_item(session, library, key=key)
            elif path == "collections":
                await make_collection(session, library, key=key)
            else:
                await make_search(session, library, key=key)

        response = await client.get(
            f"/users/1/{path}?{parameter}={','.join(keys)}&sort={parameter}List&format=keys",
            headers=AUTH,
        )

        assert response.status_code == 200
        assert response.text.split() == keys

    async def test_a_key_list_sort_needs_its_own_keys(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        response = await client.get("/users/1/items?sort=itemKeyList", headers=AUTH)
        assert response.status_code == 400
        assert response.text == "order=itemKeyList requires the itemKey parameter"

        response = await client.get(
            "/users/1/items?collectionKey=AAAA2345&sort=collectionKeyList", headers=AUTH
        )
        assert response.status_code == 400
        assert response.text == "order=collectionKeyList is not valid for this request"

    async def test_sort_asc_is_accepted_over_http(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        assert (await client.get("/users/1/items?sort=asc", headers=AUTH)).status_code == 200

    @pytest.mark.parametrize("value", ["titleCreatorYear", "titlecreatoryear", "EVERYTHING"])
    async def test_qmode_is_matched_case_insensitively(self, value: str) -> None:
        # The reference implementation lowercases before comparing.
        query = parse_list_query([("qmode", value)], sort_fields=ITEM_SORT_FIELDS)

        assert query.qmode in ("titleCreatorYear", "everything")

    async def test_startswith_is_accepted_in_either_spelling(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        item = await make_item(session, library, key="AAAA2345")
        await tag_item(session, library, item, "history")

        lower = await client.get("/users/1/tags?q=his&qmode=startswith", headers=AUTH)
        camel = await client.get("/users/1/tags?q=his&qmode=startsWith", headers=AUTH)

        assert lower.status_code == camel.status_code == 200
        assert lower.json() == camel.json() != []

    async def test_repeating_item_type_is_rejected(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        response = await client.get("/users/1/items?itemType=book&itemType=thesis", headers=AUTH)

        assert response.status_code == 400
        assert response.text == "Cannot specify 'itemType' more than once"

    async def test_a_zero_limit_falls_back_to_the_default(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        for index in range(30):
            await make_item(session, library, key=f"AAA{index:05d}")

        body = (await client.get("/users/1/items?limit=0", headers=AUTH)).json()

        assert len(body) == 25

    async def test_date_prefixed_sorts_count_down_by_default(self) -> None:
        # Any field whose name starts with "date" defaults to descending.
        for sort in ("dateAdded", "dateModified", "date"):
            query = parse_list_query([("sort", sort)], sort_fields=ITEM_SORT_FIELDS)
            assert query.direction is Direction.DESCENDING, sort

        query = parse_list_query([("sort", "title")], sort_fields=ITEM_SORT_FIELDS)
        assert query.direction is Direction.ASCENDING

    @pytest.mark.parametrize("sort", ["extra", "serverDateModified"])
    async def test_extra_sort_fields_from_the_reference_are_accepted(self, sort: str) -> None:
        assert parse_list_query([("sort", sort)], sort_fields=ITEM_SORT_FIELDS).sort == sort

    async def test_num_items_is_not_a_valid_item_sort(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        # numItems is only meaningful for tags.
        response = await client.get("/users/1/items?sort=numItems", headers=AUTH)

        assert response.status_code == 400


class TestFormatDefaults:
    def test_keys_and_versions_default_to_unlimited(self) -> None:
        from altero.pagination import UNLIMITED
        from altero.query import default_limit, limit_maximum

        for response_format in (Format.KEYS, Format.VERSIONS):
            assert default_limit(response_format) == UNLIMITED
            assert limit_maximum(response_format) == UNLIMITED

    def test_json_keeps_the_documented_bounds(self) -> None:
        from altero.query import default_limit, limit_maximum

        assert default_limit(Format.JSON) == 25
        assert limit_maximum(Format.JSON) == 100


class TestOneObjectsVersion:
    """``Last-Modified-Version`` on a request for one object is that object's
    version, as upstream's controllers set it, not the library's."""

    @pytest.mark.parametrize(
        "path", ["items/AAAA2345", "collections/CCCC2345", "searches/SSSS2345"]
    )
    @pytest.mark.parametrize("query", ["", "?format=atom"])
    async def test_reading_one_reports_its_own_version(
        self,
        client: httpx2.AsyncClient,
        session: AsyncSession,
        library: Library,
        path: str,
        query: str,
    ) -> None:
        await make_item(session, library, key="AAAA2345", version=4)
        await make_collection(session, library, key="CCCC2345", version=4)
        await make_search(session, library, key="SSSS2345", version=4)

        response = await client.get(f"/users/1/{path}{query}", headers=AUTH)

        assert response.status_code == 200
        assert response.headers["Last-Modified-Version"] == "4"

    @pytest.mark.parametrize(
        "path", ["items/AAAA2345", "collections/CCCC2345", "searches/SSSS2345"]
    )
    async def test_a_stale_write_to_one_reports_its_version(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library, path: str
    ) -> None:
        """Upstream's version.test.js: the client learns what it is behind."""
        await make_item(session, library, key="AAAA2345", version=4)
        await make_collection(session, library, key="CCCC2345", version=4)
        await make_search(session, library, key="SSSS2345", version=4)

        response = await client.patch(
            f"/users/1/{path}",
            headers=AUTH | {"If-Unmodified-Since-Version": "3"},
            json={"title" if path.startswith("items") else "name": "New"},
        )

        assert response.status_code == 412
        assert response.headers["Last-Modified-Version"] == "4"

    @pytest.mark.parametrize(
        ("path", "body"),
        [
            ("items/AAAA2345", {"title": "New"}),
            ("collections/CCCC2345", {"name": "New"}),
            ("searches/SSSS2345", {"name": "New"}),
            ("settings/tagColors", {"value": [{"name": "a", "color": "#FF6666"}]}),
        ],
    )
    async def test_a_header_and_body_that_disagree_are_refused(
        self,
        client: httpx2.AsyncClient,
        session: AsyncSession,
        library: Library,
        path: str,
        body: dict[str, Any],
    ) -> None:
        """Upstream's version.test.js: which version is meant is unclear, so
        neither is taken, and no version is reported with the 400."""
        await make_item(session, library, key="AAAA2345", version=4)
        await make_collection(session, library, key="CCCC2345", version=4)
        await make_search(session, library, key="SSSS2345", version=4)

        # A setting is only ever written whole.
        response = await client.request(
            "PUT" if path.startswith("settings") else "PATCH",
            f"/users/1/{path}",
            headers=AUTH | {"If-Unmodified-Since-Version": "3"},
            json=body | {"version": 4},
        )

        assert response.status_code == 400
        assert response.text == (
            "If-Unmodified-Since-Version value does not match JSON 'version' property (3 != 4)"
        )
        assert "Last-Modified-Version" not in response.headers

    @pytest.mark.parametrize("kind", ["items", "collections", "searches"])
    async def test_what_a_read_returned_can_be_written_back_whole(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library, kind: str
    ) -> None:
        """Upstream writes the ``data`` of a response envelope sent back as it
        was read, to one object or in a batch."""
        await make_item(session, library, key="AAAA2345", version=4)
        await make_collection(session, library, key="AAAA2345", version=4)
        await make_search(
            session, library, key="AAAA2345", version=4, conditions=[("title", "contains", "x")]
        )
        name = "title" if kind == "items" else "name"
        envelope = (await client.get(f"/users/1/{kind}/AAAA2345", headers=AUTH)).json()

        envelope["data"][name] = "Put"
        put = await client.put(f"/users/1/{kind}/AAAA2345", headers=AUTH, json=envelope)
        envelope = (await client.get(f"/users/1/{kind}/AAAA2345", headers=AUTH)).json()
        envelope["data"][name] = "Posted"
        posted = await client.post(f"/users/1/{kind}", headers=AUTH, json=[envelope])

        assert put.status_code == 204
        assert posted.json()["failed"] == {}
        stored = (await client.get(f"/users/1/{kind}/AAAA2345", headers=AUTH)).json()
        assert stored["data"][name] == "Posted"

    async def test_reading_one_setting_reports_its_own_version(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        await client.put(
            "/users/1/settings/tagColors",
            headers=AUTH | {"Content-Type": "application/json"},
            json={"value": [{"name": "a", "color": "#FF6666"}]},
        )
        await client.post("/users/1/items", headers=AUTH, json=[{"itemType": "book"}])

        response = await client.get("/users/1/settings/tagColors", headers=AUTH)

        assert response.headers["Last-Modified-Version"] == "11"


class TestHead:
    """Upstream answers ``HEAD`` with the headers its ``GET`` would carry."""

    @pytest.mark.parametrize(
        "path", ["/users/1/items", "/users/1/items/AAAA2345", "/users/1/collections"]
    )
    async def test_it_answers_with_the_headers_alone(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library, path: str
    ) -> None:
        await make_item(session, library, key="AAAA2345", version=4)

        got = await client.get(path, headers=AUTH)
        head = await client.head(path, headers=AUTH)

        assert head.status_code == 200
        assert head.content == b""
        for name in ("Last-Modified-Version", "Total-Results", "Content-Type"):
            assert head.headers.get(name) == got.headers.get(name)

    async def test_a_refusal_is_the_same(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        response = await client.head("/users/1/items/ZZZZ2345", headers=AUTH)

        assert response.status_code == 404
        assert response.content == b""


class TestAVersionAheadOfTheLibraryIsAccepted:
    """A client may assert a version the library has never reached.

    ``Zotero_Libraries::updateVersionAndTimestamp`` bumps the counter with
    ``WHERE libraryID=? AND version <= ?`` and answers 412 only when that
    matches no row. A precondition *ahead* of the library therefore passes, and
    the write is stamped with a version lower than the one the client sent.

    Upstream cannot reach this state: a shard's counter only moves forward for
    the life of the database, so no client can hold a version the server never
    issued. altero can — recreating the database restarts the counter at zero
    while a client keeps its sync state. The desktop application then refuses
    the response with "_libraryStorageVersion cannot decrease" and retries
    forever, each attempt writing the same objects again.

    The behaviour is upstream's and stays. ``altero library set-version`` exists
    to lift a rebuilt library back over what its clients remember.
    """

    async def test_a_precondition_ahead_of_the_library_is_not_a_conflict(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        response = await client.post(
            "/users/1/collections",
            headers=AUTH | {"If-Unmodified-Since-Version": "99"},
            json=[{"name": "Fiction"}],
        )

        assert response.status_code == 200
        # Stamped from the library's own counter, not from what the client sent.
        assert response.json()["successful"]["0"]["version"] == 11
        assert response.headers["Last-Modified-Version"] == "11"

    async def test_a_delete_ahead_of_the_library_is_not_a_conflict(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345")

        response = await client.delete(
            "/users/1/items/AAAA2345",
            headers=AUTH | {"If-Unmodified-Since-Version": "99"},
        )

        assert response.status_code == 204
        assert response.headers["Last-Modified-Version"] == "11"

    async def test_the_impossible_claim_is_logged(
        self,
        client: httpx2.AsyncClient,
        library: Library,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        # The response cannot say anything -- it has to stay what upstream
        # sends -- so the diagnosis goes to the log the operator can read.
        with caplog.at_level(logging.WARNING, logger=WRITES_LOGGER):
            response = await client.post(
                "/users/1/collections",
                headers=AUTH | {"If-Unmodified-Since-Version": "99"},
                json=[{"name": "Fiction"}],
            )

        assert response.status_code == 200
        (record,) = caplog.records
        assert "99" in record.message
        assert "10" in record.message
        assert "user/1" in record.message

    async def test_an_ordinary_write_logs_nothing(
        self, client: httpx2.AsyncClient, library: Library, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING, logger=WRITES_LOGGER):
            response = await client.post(
                "/users/1/collections",
                headers=AUTH | {"If-Unmodified-Since-Version": "10"},
                json=[{"name": "Fiction"}],
            )

        assert response.status_code == 200
        assert caplog.records == []


class TestVerifiedAgainstALiveLibrary:
    """Shapes confirmed by read-only requests against a real Zotero library.

    These settle points that neither the documentation nor the dataserver source
    made obvious, and replace what was previously guesswork.
    """

    async def test_a_tag_carries_no_top_level_version(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        # The live envelope is {tag, links, meta} only. Tag versions reach a
        # client through format=versions instead.
        item = await make_item(session, library, key="AAAA2345")
        await tag_item(session, library, item, "fiction")

        (body,) = (await client.get("/users/1/tags", headers=AUTH)).json()

        assert set(body) == {"tag", "links", "meta"}
        assert set(body["meta"]) == {"type", "numItems"}

    async def test_the_library_block_carries_no_self_link(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        # Upstream puts only an `alternate` link here, pointing at its web UI.
        await make_item(session, library, key="AAAA2345")

        body = (await client.get("/users/1/items/AAAA2345", headers=AUTH)).json()

        assert "self" not in body["library"]["links"]

    async def test_an_unparseable_limit_falls_back_to_the_default(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        # `limit=abc` answers 200 upstream, not 400: a non-numeric value is
        # simply ignored.
        for index in range(30):
            await make_item(session, library, key=f"AAA{index:05d}")

        response = await client.get("/users/1/items?limit=abc", headers=AUTH)

        assert response.status_code == 200
        assert len(response.json()) == 25

    async def test_an_unparseable_start_is_ignored(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345")

        response = await client.get("/users/1/items?start=abc", headers=AUTH)

        assert response.status_code == 200

    async def test_backward_links_omit_a_zero_start(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        # Upstream writes `?limit=2` rather than `?limit=2&start=0`.
        for index in range(6):
            await make_item(session, library, key=f"AAA{index:05d}")

        link = (await client.get("/users/1/items?limit=2&start=2", headers=AUTH)).headers["Link"]
        first = next(part for part in link.split(", ") if 'rel="first"' in part)

        assert "start=" not in first

    async def test_error_bodies_name_the_object(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        item = await client.get("/users/1/items/ZZZZ2345", headers=AUTH)
        collection = await client.get("/users/1/collections/ZZZZ2345", headers=AUTH)
        search = await client.get("/users/1/searches/ZZZZ2345", headers=AUTH)

        assert item.text == "Item does not exist"
        assert collection.text == "Collection not found"
        assert search.text == "Search not found"

    async def test_an_invalid_item_type_filter_names_the_parameter(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        response = await client.get("/users/1/items?itemType=bogus", headers=AUTH)

        assert response.status_code == 400
        assert response.text == "Invalid itemType 'bogus'"

    async def test_creator_summaries_match_the_live_forms(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        # Confirmed live: one name alone, two joined by "and", three or more
        # abbreviated with "et al.".
        await make_item(session, library, key="AAAA2345", creators=[("author", "A", "Smith")])
        await make_item(
            session,
            library,
            key="BBBB2345",
            creators=[("author", "A", "Smith"), ("author", "B", "Myers")],
        )
        await make_item(
            session,
            library,
            key="CCCC2345",
            creators=[
                ("author", "A", "Ranganathan"),
                ("author", "B", "Two"),
                ("author", "C", "Three"),
            ],
        )

        body = {
            i["key"]: i["meta"].get("creatorSummary")
            for i in (await client.get("/users/1/items", headers=AUTH)).json()
        }

        assert body["AAAA2345"] == "Smith"
        assert body["BBBB2345"] == "Smith and Myers"
        assert body["CCCC2345"] == "Ranganathan et al."

    async def test_an_item_without_creators_omits_the_summary(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345")

        body = (await client.get("/users/1/items/AAAA2345", headers=AUTH)).json()

        assert "creatorSummary" not in body["meta"]
        assert body["meta"]["numChildren"] == 0
