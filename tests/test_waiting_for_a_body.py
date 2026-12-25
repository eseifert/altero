"""No request holds a database connection while its body is still arriving.

There are only so many connections, and how fast a body arrives is the
sender's choice: sixteen slow ones held every connection there was, and every
other request waited until it failed.
"""

import asyncio
from pathlib import Path
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.types import Message

from altero.models import LibraryType
from altero.services import storelayout, transfer
from tests.factories import make_api_key, make_group, make_user
from tests.test_web_routes import csrf_headers, register

KEY = "P9NiFoyLeZu2bZNvvuQPDWsd"
CLIENT = {"Zotero-API-Key": KEY, "If-Unmodified-Since-Version": "0", "If-None-Match": "*"}


async def held_while_waiting(
    app: FastAPI, method: str, path: str, headers: dict[str, str]
) -> list[int]:
    """Send no body, and return the connections in use each time one is asked for."""
    held: list[int] = []

    async def receive() -> Message:
        held.append(app.state.database.engine.pool.checkedout())
        return {"type": "http.disconnect"}

    async def send(message: Message) -> None:
        pass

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
    # Raises nothing: a client that leaves is no error of the server's to log.
    await app(scope, receive, send)
    return held


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/users/1/items"),
        ("PUT", "/users/1/items/ABCD2345"),
        ("PATCH", "/users/1/items/ABCD2345"),
        ("POST", "/users/1/collections"),
        ("PUT", "/users/1/collections/ABCD2345"),
        ("POST", "/users/1/searches"),
        ("PUT", "/users/1/searches/ABCD2345"),
        ("POST", "/users/1/settings"),
        ("PUT", "/users/1/settings/tagColors"),
        ("POST", "/users/1/fulltext"),
        ("PATCH", "/users/1/tags/old"),
        ("POST", "/groups"),
        ("PUT", "/groups/50"),
        ("PATCH", "/groups/50"),
        ("POST", "/groups/50/users"),
        ("PUT", "/groups/50/users/1"),
        ("POST", "/keys/sessions"),
        ("POST", "/groups/50/items"),
        ("PUT", "/groups/50/items/ABCD2345"),
        ("PATCH", "/groups/50/items/ABCD2345"),
        ("POST", "/groups/50/collections"),
        ("PUT", "/groups/50/collections/ABCD2345"),
        ("POST", "/groups/50/searches"),
        ("PUT", "/groups/50/searches/ABCD2345"),
        ("POST", "/groups/50/settings"),
        ("PUT", "/groups/50/settings/tagColors"),
        ("POST", "/groups/50/fulltext"),
        ("PUT", "/groups/50/items/ABCD2345/fulltext"),
        ("PATCH", "/groups/50/tags/old"),
    ],
)
async def test_a_write_holds_none(
    app: FastAPI, client: httpx2.AsyncClient, session: AsyncSession, method: str, path: str
) -> None:
    await make_user(session, user_id=1)
    await make_api_key(session, key=KEY, user_id=1, all_groups_read=True, all_groups_write=True)
    await make_group(session, group_id=50, owner_id=1)
    await session.close()

    held = await held_while_waiting(
        app, method, path, CLIENT | {"Content-Type": "application/json", "Content-Length": "2"}
    )

    assert held
    assert set(held) == {0}


@pytest.mark.parametrize("library", ["/users/1", "/groups/50"])
async def test_an_upload_holds_none(
    app: FastAPI, client: httpx2.AsyncClient, session: AsyncSession, library: str
) -> None:
    await make_user(session, user_id=1)
    await make_api_key(session, key=KEY, user_id=1, all_groups_read=True, all_groups_write=True)
    await make_group(session, group_id=50, owner_id=1)
    await session.close()

    held = await held_while_waiting(
        app,
        "POST",
        f"{library}/items/ABCD2345/file",
        CLIENT | {"Content-Type": "application/x-www-form-urlencoded", "Content-Length": "2"},
    )

    assert held
    assert set(held) == {0}


async def test_a_restore_holds_none(
    app: FastAPI, client: httpx2.AsyncClient, session: AsyncSession
) -> None:
    assert (await register(client)).status_code == 201
    library = (await client.get("/web/libraries")).json()[0]
    await session.close()

    held = await held_while_waiting(
        app,
        "POST",
        f"/web/libraries/{library['id']}/archive",
        csrf_headers(client)
        | {
            "Cookie": "; ".join(f"{k}={v}" for k, v in client.cookies.items()),
            "Content-Type": "multipart/form-data; boundary=x",
            "Content-Length": "9",
        },
    )

    assert held
    assert set(held) == {0}


async def test_as_many_exports_as_there_are_connections_all_finish(
    app: FastAPI, session: AsyncSession, tmp_path: Path
) -> None:
    """Each read through a connection of its own while it held the request's,
    so enough of them at once waited for one another."""
    await make_user(session, user_id=1)
    await storelayout.ensure_current(session, tmp_path / "storage")  # as on starting
    await session.close()
    pool = app.state.database.engine.pool
    several = pool.size() + pool._max_overflow
    everybody_has_one = asyncio.Barrier(several)

    async def export(number: int) -> Path:
        async with app.state.database.session_factory() as own:
            await own.connection()
            await everybody_has_one.wait()
            return await transfer.export_library(
                own,
                library_type=LibraryType.USER,
                owner_id=1,
                storage_root=tmp_path / "storage",
                destination=tmp_path / f"{number}.zip",
            )

    async with asyncio.timeout(15):
        written = await asyncio.gather(*(export(number) for number in range(several)))

    assert all(path.is_file() for path in written)
