"""``/users/<id>/publications`` — the public view of My Publications.

Read anonymously, which is the point of it: upstream's own test suite defaults
to ``API::useAPIKey("")`` for the whole file and expects 200. Only items flagged
``inPublications`` appear, and only ``items`` exists -- ``publications/collections``
and ``publications/searches`` answer 404.

There is no group equivalent. My Publications belongs to a person.
"""

from datetime import datetime
from typing import Any

import httpx2
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from altero.models import CollectionItem, Item, Library, LibraryType, ProfileVisibility, User
from altero.services.auth import get_library
from tests.factories import make_api_key, make_collection, make_item, make_user, tag_item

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


@pytest.fixture
async def published(session: AsyncSession, library: Library) -> dict[str, Any]:
    """One published item, one private one, and a child of the published one."""
    public = await make_item(
        session, library, key="PUBLIC01", fields={"title": "Published"}, in_publications=True
    )
    await make_item(session, library, key="PRIVATE1", fields={"title": "Private"})
    await make_item(
        session,
        library,
        key="CHILD001",
        item_type="note",
        parent=public,
        fields={"note": "A note"},
        in_publications=True,
    )
    return {"public": "PUBLIC01", "private": "PRIVATE1", "child": "CHILD001"}


class TestReadingWithoutAKey:
    async def test_when_the_owner_last_read_a_file_is_not_shown(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """It says nothing about the work, only about the person."""
        await make_item(
            session,
            library,
            key="FILE2345",
            item_type="attachment",
            fields={"linkMode": "imported_file", "lastRead": "1766600000"},
            in_publications=True,
        )

        published = await client.get("/users/1/publications/items/FILE2345")
        own = await client.get("/users/1/items/FILE2345", headers=AUTH)

        assert "lastRead" not in published.json()["data"]
        assert own.json()["data"]["lastRead"] == 1766600000

    async def test_the_listing_is_anonymous(
        self, client: httpx2.AsyncClient, published: dict[str, Any]
    ) -> None:
        response = await client.get("/users/1/publications/items")

        assert response.status_code == 200
        assert response.headers["Last-Modified-Version"] == "10"

    async def test_only_published_items_appear(
        self, client: httpx2.AsyncClient, published: dict[str, Any]
    ) -> None:
        listing = await client.get("/users/1/publications/items")

        keys = {entry["key"] for entry in listing.json()}
        assert published["private"] not in keys
        assert published["public"] in keys

    async def test_an_empty_publications_list_is_not_an_error(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        response = await client.get("/users/1/publications/items")

        assert response.status_code == 200
        assert response.json() == []

    async def test_a_key_may_still_be_supplied(
        self, client: httpx2.AsyncClient, published: dict[str, Any]
    ) -> None:
        response = await client.get("/users/1/publications/items", headers=AUTH)

        assert response.status_code == 200

    async def test_top_excludes_children(
        self, client: httpx2.AsyncClient, published: dict[str, Any]
    ) -> None:
        listing = await client.get("/users/1/publications/items/top")

        assert [entry["key"] for entry in listing.json()] == [published["public"]]

    async def test_one_item_can_be_fetched(
        self, client: httpx2.AsyncClient, published: dict[str, Any]
    ) -> None:
        response = await client.get(f"/users/1/publications/items/{published['public']}")

        assert response.status_code == 200
        assert response.json()["data"]["title"] == "Published"

    async def test_its_links_stay_in_my_publications(
        self, client: httpx2.AsyncClient, published: dict[str, Any]
    ) -> None:
        """Upstream's publications.test.js: a reader without a key could not
        follow a link into the library itself."""
        one = await client.get(f"/users/1/publications/items/{published['child']}")
        listing = await client.get("/users/1/publications/items/top")

        assert one.json()["links"]["self"]["href"].endswith(
            f"/users/1/publications/items/{published['child']}"
        )
        assert one.json()["links"]["up"]["href"].endswith(
            f"/users/1/publications/items/{published['public']}"
        )
        assert listing.json()[0]["links"]["self"]["href"].endswith(
            f"/users/1/publications/items/{published['public']}"
        )

    async def test_one_item_is_served_in_the_format_asked_for(
        self, client: httpx2.AsyncClient, published: dict[str, Any]
    ) -> None:
        key = published["public"]

        atom = await client.get(f"/users/1/publications/items/{key}?format=atom")
        csl = await client.get(f"/users/1/publications/items/{key}?format=csljson")
        bib = await client.get(f"/users/1/publications/items/{key}?include=bib")

        assert atom.headers["content-type"] == "application/atom+xml"
        assert csl.json()["items"][0]["title"] == "Published"
        assert "Published" in bib.json()["bib"]

    async def test_children_are_not_found_by_their_private_tags(
        self, client: httpx2.AsyncClient, session: AsyncSession, published: dict[str, Any]
    ) -> None:
        """As in the list they hang under: the answer would tell who has it."""
        library = await get_library(session, LibraryType.USER, 1)
        child = await session.scalar(select(Item).where(Item.key == published["child"]))
        assert child is not None
        await tag_item(session, library, child, "private")
        where = f"/users/1/publications/items/{published['public']}/children"

        named, other = [
            (await client.get(where, params={"tag": tag})).json() for tag in ("private", "nothing")
        ]

        assert [entry["key"] for entry in named] == [published["child"]]
        assert named == other

    async def test_a_published_items_published_children_are_listed(
        self, client: httpx2.AsyncClient, session: AsyncSession, published: dict[str, Any]
    ) -> None:
        """Upstream's publications.test.js: an unpublished child stays hidden."""
        library = await get_library(session, LibraryType.USER, 1)
        parent = await session.scalar(select(Item).where(Item.key == published["public"]))
        await make_item(
            session, library, key="HIDDEN01", item_type="note", parent=parent, fields={"note": "x"}
        )

        children = await client.get(f"/users/1/publications/items/{published['public']}/children")
        private = await client.get(f"/users/1/publications/items/{published['private']}/children")

        assert [entry["key"] for entry in children.json()] == [published["child"]]
        assert children.headers["Total-Results"] == "1"
        assert private.status_code == 404

    async def test_a_private_item_is_not_reachable_by_key(
        self, client: httpx2.AsyncClient, published: dict[str, Any]
    ) -> None:
        # The listing hiding it would be no use if the key still fetched it.
        response = await client.get(f"/users/1/publications/items/{published['private']}")

        assert response.status_code == 404

    async def test_the_sync_formats_work(
        self, client: httpx2.AsyncClient, published: dict[str, Any]
    ) -> None:
        versions = await client.get("/users/1/publications/items?format=versions")

        assert set(versions.json()) == {published["public"], published["child"]}


class TestWhatStaysPrivate:
    """Nothing unpublished is reached through what is published."""

    @pytest.fixture
    async def secret(self, session: AsyncSession, library: Library) -> None:
        """An unpublished item whose note was published, and a trashed one."""
        parent = await make_item(
            session, library, key="SECR2345", fields={"title": "Unpublished secret parent"}
        )
        await make_item(
            session,
            library,
            key="NQTE2345",
            item_type="note",
            parent=parent,
            fields={"note": "<p>needle</p>"},
            in_publications=True,
        )
        await make_item(
            session,
            library,
            key="BINN2345",
            fields={"title": "Thrown away"},
            in_publications=True,
            deleted=True,
        )
        await session.commit()

    @pytest.mark.parametrize(
        "query",
        ["itemKey=NQTE2345", "q=needle&qmode=everything", "format=keys", "format=json"],
    )
    async def test_an_unpublished_parent_is_not_answered_for_its_child(
        self, client: httpx2.AsyncClient, library: Library, secret: None, query: str
    ) -> None:
        response = await client.get(f"/users/1/publications/items/top?{query}")

        assert response.status_code == 200
        assert "SECR2345" not in response.text
        assert "Unpublished secret parent" not in response.text

    async def test_what_concerns_only_the_owner_is_left_out(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """Upstream's publications JSON has no tags, collections, relations,
        trash or publication flags, or dates -- all the owner's own business."""
        collection = await make_collection(session, library, key="PRIV2345", name="Private")
        item = await make_item(
            session, library, key="SHWN2345", fields={"title": "Shown"}, in_publications=True
        )
        await tag_item(session, library, item, "private tag")
        session.add(CollectionItem(collection_id=collection.id, item_id=item.id))
        await make_item(session, library, key="KIDP2345", item_type="note", parent=item)
        await session.commit()

        envelope = (await client.get("/users/1/publications/items/SHWN2345")).json()
        listed = (await client.get("/users/1/publications/items")).json()

        for entry in (envelope, next(e for e in listed if e["key"] == "SHWN2345")):
            for name in ("tags", "collections", "relations", "inPublications", "dateAdded"):
                assert name not in entry["data"], name
            # The unpublished note under it is not counted either.
            assert entry["meta"]["numChildren"] == 0

    @pytest.mark.parametrize(
        "query",
        [
            "format=ris",
            "format=bibtex",
            "format=biblatex",
            "format=csv",
            "include=data,ris",
            "include=bibtex",
            "format=atom&content=ris",
        ],
    )
    async def test_an_export_leaves_out_the_same(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library, query: str
    ) -> None:
        """Upstream exports from the publications JSON, so a format may not
        carry what the JSON leaves out."""
        item = await make_item(
            session, library, key="SHWN2345", fields={"title": "Shown"}, in_publications=True
        )
        await tag_item(session, library, item, "private tag")
        await session.commit()
        added = item.date_added.strftime("%Y-%m-%d")

        response = await client.get(f"/users/1/publications/items?{query}")

        assert response.status_code == 200
        assert "Shown" in response.text
        assert "private tag" not in response.text
        assert added not in response.text

    async def test_a_tag_it_leaves_out_does_not_filter_it(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """Upstream still filters by the tags it leaves out, which tells anybody
        which published item carries a private one. The filter is ignored, as
        ``includeTrashed`` is."""
        item = await make_item(session, library, key="SHWN2345", in_publications=True)
        await tag_item(session, library, item, "private tag")
        await make_item(session, library, key="OTHR2345", in_publications=True)
        await session.commit()

        for query in ("tag=private tag", "tag=-private tag"):
            response = await client.get(f"/users/1/publications/items?format=keys&{query}")
            assert set(response.text.split()) == {"SHWN2345", "OTHR2345"}, query

    @pytest.mark.parametrize("sort", ["dateAdded", "dateModified"])
    async def test_a_date_it_leaves_out_does_not_order_it(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library, sort: str
    ) -> None:
        """Ordered by the version every item shows instead."""
        older = await make_item(session, library, key="OLDR2345", version=2, in_publications=True)
        newer = await make_item(session, library, key="NEWR2345", version=3, in_publications=True)
        # The dates run against the versions, so the two orders differ.
        older.date_added = older.date_modified = datetime(2020, 1, 1)
        newer.date_added = newer.date_modified = datetime(2010, 1, 1)
        await session.commit()

        response = await client.get(
            f"/users/1/publications/items?format=keys&sort={sort}&direction=asc"
        )

        assert response.text.split() == ["OLDR2345", "NEWR2345"]

    async def test_a_trashed_item_is_not_found(
        self, client: httpx2.AsyncClient, library: Library, secret: None
    ) -> None:
        assert (await client.get("/users/1/publications/items/BINN2345")).status_code == 404

    async def test_the_trash_cannot_be_asked_for(
        self, client: httpx2.AsyncClient, library: Library, secret: None
    ) -> None:
        response = await client.get("/users/1/publications/items?includeTrashed=1&format=keys")

        assert "BINN2345" not in response.text


class TestTheRestOfTheSyncCycle:
    """The client polls these alongside the items, and stops on anything but a 200."""

    async def test_settings_are_empty_but_present(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        response = await client.get("/users/1/publications/settings")

        assert response.status_code == 200
        assert response.json() == []
        assert response.headers["Total-Results"] == "0"
        assert response.headers["Last-Modified-Version"] == str(library.version)

    async def test_deletions_are_an_empty_object(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        """An object, not an array: the shape a `/deleted` response has."""
        response = await client.get("/users/1/publications/deleted")

        assert response.status_code == 200
        assert response.json() == {}
        assert response.headers["Last-Modified-Version"] == str(library.version)

    async def test_both_are_readable_without_a_key(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        for path in ("settings", "deleted"):
            assert (await client.get(f"/users/1/publications/{path}")).status_code == 200


class TestWhatIsNotThere:
    @pytest.mark.parametrize("path", ["collections", "searches"])
    async def test_only_items_exist(
        self, client: httpx2.AsyncClient, library: Library, path: str
    ) -> None:
        response = await client.get(f"/users/1/publications/{path}")

        assert response.status_code == 404

    async def test_writing_is_refused(self, client: httpx2.AsyncClient, library: Library) -> None:
        # A public list is public to read, not to add to.
        response = await client.post(
            "/users/1/publications/items",
            headers=JSON,
            json=[{"itemType": "book", "title": "Dune"}],
        )

        assert response.status_code == 403

    async def test_a_group_has_no_publications(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        response = await client.get("/groups/2/publications/items")

        assert response.status_code == 404


class TestTheOwnersVisibilitySetting:
    """altero's one addition here, and the reason it is not decorative.

    Upstream serves this list to anybody, full stop. altero lets the owner say
    who it is for, defaulting to upstream's answer -- and enforces that choice
    on these endpoints as well as on the profile page, because a page in the
    browser that refused a stranger while `curl` still listed the same work
    would be no setting at all.
    """

    @pytest.fixture
    async def owner(self, session: AsyncSession, library: Library) -> User:
        user = await session.get(User, 1)
        assert user is not None
        return user

    async def test_public_is_the_default_and_answers_a_stranger(
        self, client: httpx2.AsyncClient, owner: User, published: dict[str, Any]
    ) -> None:
        assert owner.profile_visibility is ProfileVisibility.PUBLIC
        assert (await client.get("/users/1/publications/items")).status_code == 200

    async def test_users_refuses_a_caller_with_no_key(
        self, client: httpx2.AsyncClient, session: AsyncSession, owner: User
    ) -> None:
        owner.profile_visibility = ProfileVisibility.USERS
        await session.commit()

        response = await client.get("/users/1/publications/items")

        assert response.status_code == 403

    async def test_users_admits_a_key_this_server_issued(
        self, client: httpx2.AsyncClient, session: AsyncSession, owner: User
    ) -> None:
        owner.profile_visibility = ProfileVisibility.USERS
        await session.commit()

        response = await client.get("/users/1/publications/items", headers=AUTH)

        assert response.status_code == 200

    async def test_private_refuses_a_stranger(
        self, client: httpx2.AsyncClient, session: AsyncSession, owner: User
    ) -> None:
        owner.profile_visibility = ProfileVisibility.PRIVATE
        await session.commit()

        assert (await client.get("/users/1/publications/items")).status_code == 403

    async def test_private_refuses_somebody_elses_key(
        self, client: httpx2.AsyncClient, session: AsyncSession, owner: User
    ) -> None:
        owner.profile_visibility = ProfileVisibility.PRIVATE
        await session.commit()
        await make_user(session, user_id=2, username="grace")
        stranger = await make_api_key(session, key="ZZZZZZZZZZZZZZZZZZZZZZZZ", user_id=2)

        response = await client.get(
            "/users/1/publications/items", headers={"Zotero-API-Key": stranger.key}
        )

        assert response.status_code == 403

    async def test_the_owners_own_client_goes_on_syncing(
        self, client: httpx2.AsyncClient, session: AsyncSession, owner: User
    ) -> None:
        """Closing the page must not stop the desktop client reading its own list."""
        owner.profile_visibility = ProfileVisibility.PRIVATE
        await session.commit()

        assert (await client.get("/users/1/publications/items", headers=AUTH)).status_code == 200

    async def test_the_polls_the_client_makes_are_refused_too(
        self, client: httpx2.AsyncClient, session: AsyncSession, owner: User
    ) -> None:
        """Otherwise a closed list still reports its version to whoever asks."""
        owner.profile_visibility = ProfileVisibility.PRIVATE
        await session.commit()

        for path in ("settings", "deleted", "items/top"):
            assert (await client.get(f"/users/1/publications/{path}")).status_code == 403, path

    async def test_one_item_is_refused_by_key_as_well(
        self,
        client: httpx2.AsyncClient,
        session: AsyncSession,
        owner: User,
        published: dict[str, Any],
    ) -> None:
        owner.profile_visibility = ProfileVisibility.PRIVATE
        await session.commit()

        response = await client.get(f"/users/1/publications/items/{published['public']}")

        assert response.status_code == 403
