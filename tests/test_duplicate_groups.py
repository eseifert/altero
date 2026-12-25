"""The browser pages complete duplicate groups, independently of item pages."""

import time
from datetime import datetime

import httpx2
from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from altero.keys import generate_key
from altero.models import Item, ItemField, Library, LibraryType
from altero.services import admin, duplicates
from altero.services.auth import get_library
from tests import factories
from tests.test_web_routes import register


async def seed(client: httpx2.AsyncClient, session: AsyncSession) -> tuple[int, list[str]]:
    await register(client)
    library = await session.scalar(select(Library).where(Library.owner_id == 1))
    assert library is not None
    keys = []
    for title, doi, year, added in [
        ("Alpha", "10.1234/shared", "2000", 2022),
        ("Beta", "10.1234/shared", "2000", 2020),
        ("Beta", "10.1234/other", "2000", 2021),
        ("Gamma", "", "2010", 2024),
        ("Gamma", "", "2010", 2023),
    ]:
        item = await factories.make_item(
            session,
            library,
            item_type="journalArticle",
            fields={"title": title, "DOI": doi, "date": year},
        )
        item.date_added = datetime(added, 1, 1)
        keys.append(item.key)
    await session.commit()
    return library.id, keys


async def test_groups_follow_matching_links_and_put_the_oldest_first(
    client: httpx2.AsyncClient, session: AsyncSession
) -> None:
    library, keys = await seed(client, session)
    response = await client.get(
        f"/web/libraries/{library}/items?scope=duplicates&grouped=true&sort=title&direction=asc&limit=1"
    )
    body = response.json()
    assert response.status_code == 200
    assert body.get("groups") == [[keys[1], keys[2], keys[0]]]
    assert body["total"] == 5
    assert body["totalGroups"] == 2
    second = (
        await client.get(
            f"/web/libraries/{library}/items?scope=duplicates&grouped=true&sort=title&direction=asc&limit=1&start=1"
        )
    ).json()
    assert second["groups"] == [[keys[4], keys[3]]]
    assert [row["key"] for row in second["items"]] == [keys[4], keys[3]]


async def test_many_items_of_one_title_are_compared_in_linear_time(session: AsyncSession) -> None:
    """Each was compared with every other: 8,000 took half a minute, during
    which the server answered nobody."""
    await factories.make_user(session, user_id=1)
    library = await get_library(session, LibraryType.USER, 1)
    count = 4_000
    await session.execute(
        insert(Item),
        [
            {"library_id": library.id, "key": generate_key(), "version": 1, "item_type": "book"}
            for _ in range(count)
        ],
    )
    ids = list(await session.scalars(select(Item.id)))
    await session.execute(
        insert(ItemField), [{"item_id": id_, "field": "title", "value": "Untitled"} for id_ in ids]
    )
    await session.commit()
    started = time.process_time()

    assert len(await duplicates.duplicate_item_ids(session, library)) == count
    assert time.process_time() - started < 3


async def test_an_item_without_a_creator_joins_those_that_name_different_ones(
    session: AsyncSession,
) -> None:
    """By the year, where one of the two states no creator; never where both do."""
    await factories.make_user(session, user_id=1)
    library = await get_library(session, LibraryType.USER, 1)

    async def book(date: str, *surnames: str) -> int:
        item = await factories.make_item(
            session,
            library,
            fields={"title": "Letters", "date": date},
            creators=[("author", "", surname) for surname in surnames],
        )
        return item.id

    ada, grace = await book("1999", "Lovelace"), await book("1999", "Hopper")
    alone = await book("2001", "Turing")
    assert await duplicates.duplicate_item_ids(session, library) == set()

    nobody = await book("1999")
    duplicates.reset()
    assert await duplicates.duplicate_item_ids(session, library) == {ada, grace, nobody}

    second = await book("2005", "Turing", "Church")
    duplicates.reset()
    assert await duplicates.duplicate_item_ids(session, library) == {
        ada,
        grace,
        nobody,
        alone,
        second,
    }


async def test_search_finds_the_whole_group_and_legacy_item_paging_stays_available(
    client: httpx2.AsyncClient, session: AsyncSession
) -> None:
    library, keys = await seed(client, session)
    body = (
        await client.get(
            f"/web/libraries/{library}/items?scope=duplicates&grouped=true&q=Beta&limit=1"
        )
    ).json()
    assert body.get("groups") == [[keys[1], keys[2], keys[0]]]
    assert len(body["items"]) == 3
    assert body["totalGroups"] == 1
    legacy = (
        await client.get(f"/web/libraries/{library}/items?scope=duplicates&q=Beta&limit=1")
    ).json()
    assert len(legacy["items"]) == 1
    assert legacy["total"] == 2
    assert "groups" not in legacy


async def test_grouping_requires_the_duplicates_scope_and_library_access(
    client: httpx2.AsyncClient, session: AsyncSession
) -> None:
    library, _ = await seed(client, session)
    assert (await client.get(f"/web/libraries/{library}/items?grouped=true")).status_code == 400
    stranger = await admin.create_user(session, username="grace")
    other = await session.scalar(select(Library).where(Library.owner_id == stranger.id))
    assert other is not None
    assert (
        await client.get(f"/web/libraries/{other.id}/items?scope=duplicates&grouped=true")
    ).status_code == 403


async def test_grouped_export_includes_members_that_did_not_match_the_search(
    client: httpx2.AsyncClient, session: AsyncSession
) -> None:
    library, _ = await seed(client, session)
    response = await client.get(
        f"/web/libraries/{library}/items/export?scope=duplicates&grouped=true&q=Beta&format=ris"
    )
    assert response.status_code == 200
    assert response.text.count("TY  - ") == 3
    assert "Alpha" in response.text
    assert (
        await client.get(f"/web/libraries/{library}/items/export?grouped=true&format=ris")
    ).status_code == 400
