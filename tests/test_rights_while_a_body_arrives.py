"""A write is allowed by what holds once its body has arrived.

How long a body takes is the sender's choice. What a request was allowed when
it began used to be believed until it ended, so one kept waiting by a member
was still carried out after they had been removed from the group.
"""

import json
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any
from urllib.parse import urlencode

import httpx2
import pytest
from fastapi import FastAPI
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.types import Message

from altero.models import ApiKey, GroupMember, Library, LibraryType, User
from altero.services.auth import get_library
from tests.factories import (
    make_api_key,
    make_collection,
    make_group,
    make_item,
    make_search,
    make_user,
    tag_item,
)

KEY = "P9NiFoyLeZu2bZNvvuQPDWsd"
MEMBER = 2
JSON = "application/json"
FORM = "application/x-www-form-urlencoded"

Change = Callable[[AsyncSession], Awaitable[Any]]


async def removed(session: AsyncSession) -> None:
    await session.execute(delete(GroupMember).where(GroupMember.user_id == MEMBER))


async def demoted(session: AsyncSession) -> None:
    await session.execute(
        update(GroupMember)
        .where(GroupMember.user_id == MEMBER)
        .values(role="member", permission="read")
    )


async def revoked(session: AsyncSession) -> None:
    await session.execute(delete(ApiKey).where(ApiKey.user_id == MEMBER))


async def suspended(session: AsyncSession) -> None:
    await session.execute(
        update(User).where(User.id == MEMBER).values(disabled_at=datetime(2026, 1, 1))
    )


async def send(
    app: FastAPI,
    method: str,
    path: str,
    body: Any,
    *,
    meanwhile: Change | None = None,
) -> int:
    """Send a request whose body arrives only after ``meanwhile``; return its status."""
    content = body if isinstance(body, str) else json.dumps(body)
    status = 0
    waiting = True

    async def receive() -> Message:
        nonlocal waiting
        if not waiting:
            return {"type": "http.disconnect"}
        waiting = False
        if meanwhile is not None:
            async with app.state.database.session_factory() as session:
                await meanwhile(session)
                await session.commit()
        return {"type": "http.request", "body": content.encode(), "more_body": False}

    async def answer(message: Message) -> None:
        nonlocal status
        if message["type"] == "http.response.start":
            status = message["status"]

    headers = {
        "Zotero-API-Key": KEY,
        "If-Unmodified-Since-Version": "0",
        "If-None-Match": "*",
        "Content-Type": FORM if isinstance(body, str) else JSON,
        "Content-Length": str(len(content)),
    }
    path, _, query = path.partition("?")
    scope: dict[str, Any] = {
        "type": "http",
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": query.encode(),
        "root_path": "",
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
        "client": ("127.0.0.1", 1),
        "server": ("testserver", 80),
    }
    await app(scope, receive, answer)
    return status


@pytest.fixture
async def library(client: httpx2.AsyncClient, session: AsyncSession) -> Library:
    """A group with one of everything, in which ``KEY`` acts for an administrator."""
    for user_id, name in ((1, "owner"), (MEMBER, "mallory"), (3, "other")):
        await make_user(session, user_id=user_id, username=name)
    await make_group(session, group_id=50, owner_id=1, members={MEMBER: "admin", 3: "member"})
    await make_api_key(
        session, key=KEY, user_id=MEMBER, all_groups_read=True, all_groups_write=True
    )
    library = await get_library(session, LibraryType.GROUP, 50)
    item = await make_item(session, library, key="ABCD2345", fields={"title": "Old"}, version=0)
    await tag_item(session, library, item, "old")
    await make_item(
        session,
        library,
        key="FFFF2345",
        item_type="attachment",
        version=0,
        fields={"linkMode": "imported_file", "contentType": "application/pdf"},
    )
    await make_collection(session, library, key="CCCC2345", version=0)
    await make_search(session, library, key="SSSS2345", version=0)
    await session.commit()
    return library


UPLOAD = urlencode({"md5": "a" * 32, "filename": "a.pdf", "filesize": 3, "mtime": 1})

CONDITIONS = [{"condition": "title", "operator": "contains", "value": "x"}]
COLORS = [{"name": "old", "color": "#990000"}]

WRITES = [
    ("POST", "/groups/50/items", [{"itemType": "book"}]),
    ("PUT", "/groups/50/items/ABCD2345", {"itemType": "book"}),
    ("PATCH", "/groups/50/items/ABCD2345", {"title": "New"}),
    ("POST", "/groups/50/collections", [{"name": "New"}]),
    ("PUT", "/groups/50/collections/CCCC2345", {"name": "New"}),
    ("POST", "/groups/50/searches", [{"name": "New", "conditions": CONDITIONS}]),
    ("PUT", "/groups/50/searches/SSSS2345", {"name": "New", "conditions": CONDITIONS}),
    ("POST", "/groups/50/settings", {"tagColors": {"value": COLORS}}),
    ("PUT", "/groups/50/settings/tagColors", {"value": COLORS}),
    ("POST", "/groups/50/fulltext", [{"key": "FFFF2345", "content": "New"}]),
    ("PUT", "/groups/50/items/FFFF2345/fulltext", {"content": "New"}),
    ("PATCH", "/groups/50/tags/old", {"tag": "new"}),
    ("POST", "/groups/50/items/FFFF2345/file", UPLOAD),
]


async def _version(app: FastAPI, library_id: int) -> int | None:
    async with app.state.database.session_factory() as session:
        return await session.scalar(select(Library.version).where(Library.id == library_id))


#: What only an administrator may do.
ADMINISTRATION = [
    ("PATCH", "/groups/50", {"type": "PublicOpen", "libraryReading": "all"}),
    ("PUT", "/groups/50", {"name": "Taken over"}),
    ("PUT", "/groups/50/users/3", {"role": "admin"}),
    ("POST", "/groups/50/users", {"username": "nobody"}),
]


@pytest.mark.parametrize(("method", "path", "body"), WRITES)
async def test_a_write_is_refused_once_its_sender_may_only_read(
    app: FastAPI, library: Library, method: str, path: str, body: Any
) -> None:
    before = await _version(app, library.id)

    assert await send(app, method, path, body, meanwhile=demoted) == 403
    assert await _version(app, library.id) == before


@pytest.mark.parametrize(("method", "path", "body"), WRITES)
async def test_it_is_carried_out_if_nothing_changed(
    app: FastAPI, library: Library, method: str, path: str, body: Any
) -> None:
    assert await send(app, method, path, body) in (200, 204)


@pytest.mark.parametrize("meanwhile", [removed, revoked, suspended])
async def test_nor_by_a_removed_member_a_revoked_key_or_a_suspended_account(
    app: FastAPI, library: Library, meanwhile: Change
) -> None:
    before = await _version(app, library.id)
    book = [{"itemType": "book"}]

    assert await send(app, "POST", "/groups/50/items", book, meanwhile=meanwhile) == 403
    assert await _version(app, library.id) == before


@pytest.mark.parametrize("meanwhile", [removed, demoted, revoked])
@pytest.mark.parametrize(("method", "path", "body"), ADMINISTRATION)
async def test_a_group_is_administered_by_who_still_administers_it(
    app: FastAPI, library: Library, method: str, path: str, body: Any, meanwhile: Change
) -> None:
    before = await _version(app, library.id)

    assert await send(app, method, path, body, meanwhile=meanwhile) == 403
    assert await _version(app, library.id) == before


@pytest.mark.parametrize(("method", "path", "body"), ADMINISTRATION)
async def test_and_is_if_nothing_changed(
    app: FastAPI, library: Library, method: str, path: str, body: Any
) -> None:
    assert await send(app, method, path, body) in (200, 202)
