"""How much of a request body is read before anything is decided.

FastAPI reads a body into a route's model before it checks the route's
credentials, so a body sent to the sign-in form was read whole, however large,
and only then refused. Each body is now held to what its route can need, and
counted as it arrives, whatever ``Content-Length`` said.
"""

from collections.abc import AsyncIterator

import httpx2
import pytest
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.types import Receive, Scope, Send

from altero.api import bodylimit
from altero.api.bodylimit import BodyLimitMiddleware
from tests.factories import make_api_key, make_user

KEY = "P9NiFoyLeZu2bZNvvuQPDWsd"


async def nothing(scope: Scope, receive: Receive, send: Send) -> None:
    """An application for the middleware to stand in front of."""


@pytest.mark.parametrize(
    ("path", "limit"),
    [
        ("/users/1/items", bodylimit.API_BYTES),
        ("/groups/7/fulltext", bodylimit.API_BYTES),
        ("/keys/sessions", bodylimit.PUBLIC_BYTES),
        ("/keys/sessions/", bodylimit.PUBLIC_BYTES),
        ("/web/auth/login", bodylimit.PUBLIC_BYTES),
        ("/web/registration/apply", bodylimit.PUBLIC_BYTES),
        ("/web/link/lookup", bodylimit.PUBLIC_BYTES),
        ("/web/invitations/token/answer", bodylimit.PUBLIC_BYTES),
        ("/web/auth/saml/campus/acs", bodylimit.WEB_BYTES),
        ("/web/libraries/1/items/ABCD2345", bodylimit.WEB_BYTES),
        ("/oauth/token", bodylimit.OAUTH_BYTES),
        ("/storage/upload/abc", 10 + bodylimit.UPLOAD_OVERHEAD),
        ("/web/libraries/1/items/ABCD2345/file", 10 + bodylimit.UPLOAD_OVERHEAD),
        ("/web/libraries/1/attachments", 10 + bodylimit.UPLOAD_OVERHEAD),
        ("/web/libraries/1/archive", None),
    ],
)
def test_each_route_is_held_to_what_it_can_need(path: str, limit: int | None) -> None:
    middleware = BodyLimitMiddleware(app=nothing, upload_bytes=10)

    assert middleware.limit(path) == limit


@pytest.fixture
def small(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bodylimit, "PUBLIC_BYTES", 1000)
    monkeypatch.setattr(bodylimit, "WEB_BYTES", 1000)
    monkeypatch.setattr(bodylimit, "API_BYTES", 1000)


async def chunks(size: int) -> AsyncIterator[bytes]:
    """A body sent in pieces, with no ``Content-Length`` to go by."""
    for _ in range(size // 100):
        yield b" " * 100


async def test_a_declared_body_past_the_limit_is_refused_unread(
    client: httpx2.AsyncClient, small: None
) -> None:
    response = await client.post(
        "/web/auth/login",
        content=b'{"username": "' + b"a" * 5000 + b'"}',
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 413
    assert response.text == "Request body is larger than 1000 bytes"


async def test_an_undeclared_body_is_refused_once_it_passes_the_limit(
    client: httpx2.AsyncClient, small: None
) -> None:
    response = await client.post(
        "/web/auth/login", content=chunks(100_000), headers={"Content-Type": "application/json"}
    )

    assert response.status_code == 413


async def test_an_api_write_past_the_limit_is_refused(
    client: httpx2.AsyncClient, session: AsyncSession, small: None
) -> None:
    await make_user(session, user_id=1)
    await make_api_key(session, key=KEY, user_id=1)
    await session.commit()

    response = await client.post(
        "/users/1/items",
        content=chunks(100_000),
        headers={"Content-Type": "application/json", "Zotero-API-Key": KEY},
    )

    assert response.status_code == 413


async def test_a_body_inside_the_limit_reaches_the_route(
    client: httpx2.AsyncClient, small: None
) -> None:
    response = await client.post(
        "/web/auth/login",
        json={"username": "nobody", "password": "wrong"},
    )

    assert response.status_code == 401
