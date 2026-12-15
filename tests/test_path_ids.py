"""Ids that no row can have.

A path's id past what an id column holds -- 64 bits on SQLite, 32 on
PostgreSQL -- failed as the database was asked for it, with a 500. It names
nothing, and is answered as a missing object is: 404.
"""

import importlib
import pkgutil
import typing

import httpx2
import pytest
from fastapi.routing import APIRoute
from sqlalchemy.ext.asyncio import AsyncSession

from altero.api import routes
from altero.api.deps import PathId
from tests import factories
from tests.test_web_routes import csrf_headers, register

ADMIN = {"Zotero-API-Key": "AdminKeyAdminKeyAdminKey", "If-Unmodified-Since-Version": "0"}
#: Past SQLite's integers, and so past PostgreSQL's too.
HUGE = 2**63


def test_every_id_in_a_path_is_held_to_the_range() -> None:
    plain = [
        f"{route.path} {param.name}"
        for module in pkgutil.iter_modules(routes.__path__)
        for route in importlib.import_module(f"{routes.__name__}.{module.name}").router.routes
        if isinstance(route, APIRoute)
        for param in route.dependant.path_params
        # An id is looked up in a column; a number that is only compared, as
        # a signed address's expiry is, can be as large as it likes.
        if param.name.endswith("id")
        and param.field_info.annotation is int
        and param.field_info.metadata != list(typing.get_args(PathId)[1:])
    ]

    assert plain == []


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/web/libraries/{id}/items"),
        ("GET", "/web/groups/{id}"),
        ("DELETE", "/web/account/keys/{id}"),
        ("DELETE", "/web/account/sessions/{id}"),
        ("PATCH", "/web/shares/{id}"),
    ],
)
@pytest.mark.parametrize("value", [HUGE, 2**31])
async def test_the_browser_finds_nothing_there(
    client: httpx2.AsyncClient, method: str, path: str, value: int
) -> None:
    assert (await register(client)).status_code == 201

    response = await client.request(
        method, path.format(id=value), headers=csrf_headers(client), json={}
    )

    assert response.status_code == 404


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
async def test_nor_does_a_group_s_roster(
    client: httpx2.AsyncClient, session: AsyncSession, method: str
) -> None:
    await factories.make_user(session, user_id=1, username="ada")
    await factories.make_api_key(
        session, key=ADMIN["Zotero-API-Key"], user_id=1, all_groups_write=True
    )
    await factories.make_group(session, group_id=100, owner_id=1)

    response = await client.request(
        method, f"/groups/100/users/{HUGE}", headers=ADMIN, json={"role": "member"}
    )

    assert response.status_code == 404


@pytest.mark.parametrize(
    "path",
    [
        f"/web/shared-files/{HUGE}/1/signature/ABCD2345/file",
        f"/web/library-files/{HUGE}/1/1/signature/ABCD2345/file",
    ],
)
async def test_a_signed_file_address_names_an_id_a_column_can_hold(
    client: httpx2.AsyncClient, path: str
) -> None:
    assert (await client.get(path)).status_code == 404
