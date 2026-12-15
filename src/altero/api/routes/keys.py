"""Endpoints describing API keys and the login handshake."""

from typing import Any

from fastapi import APIRouter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request
from starlette.responses import (
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
)

from altero import serializers
from altero.api.deps import MAX_ID, ApiKeyDep, BaseUrlDep, SessionDep
from altero.api.jsonbody import read_json
from altero.api.spa import MOUNT_PATH, is_built
from altero.errors import ForbiddenError, InvalidInputError, NotFoundError
from altero.models import ApiKey, Library
from altero.services import auth, streaming
from altero.services import login as login_service

router = APIRouter(tags=["keys"])


async def _own_key(session: AsyncSession, credential: auth.Credential | None) -> ApiKey:
    """Return the ``api_keys`` row this request was made with, or refuse.

    These endpoints are about a key as an object -- what it grants, and revoking
    it. An OAuth access token is a credential but not a key: it has no row here,
    it is not what a person revokes (they disconnect the application), and
    ``DELETE /keys/current`` would have nothing to delete. Refused rather than
    approximated, so a client cannot half-manage a credential of a kind these
    endpoints were never about.
    """
    if credential is None or credential.key_id is None:
        raise ForbiddenError("Invalid key")

    api_key = await session.get(ApiKey, credential.key_id)
    if api_key is None:  # pragma: no cover - the row was just authenticated
        raise ForbiddenError("Invalid key")
    return api_key


async def _key_payload(session: AsyncSession, api_key: ApiKey) -> dict[str, Any]:
    """Render a key and the access it grants."""
    user = await auth.get_user(session, api_key.user_id)

    # Per-group overrides are stored against the internal library id, but the
    # response identifies groups by the id that appears in URLs.
    overrides: dict[int, dict[str, bool]] = {}
    for entry in await auth.list_group_overrides(session, api_key):
        library = await session.get(Library, entry.library_id)
        if library is not None:
            overrides[library.owner_id] = {"library": entry.read, "write": entry.write}

    return serializers.api_key(api_key, user, overrides)


@router.get("/keys/current")
async def get_current_key(session: SessionDep, api_key: ApiKeyDep) -> dict[str, Any]:
    """Return the access granted by the key the request was made with.

    This is the first thing the desktop client asks for after storing a key.
    """
    return await _key_payload(session, await _own_key(session, api_key))


@router.delete("/keys/current", status_code=204)
async def delete_current_key(session: SessionDep, api_key: ApiKeyDep) -> Response:
    """Revoke the key the request was made with, unlinking the client."""
    own = await _own_key(session, api_key)
    await session.delete(own)
    # The client's own streaming connection, too, stops hearing of its libraries.
    streaming.note_access_change(session.sync_session, own.user_id)
    await session.commit()
    return Response(status_code=204)


@router.post("/keys/sessions", status_code=201)
async def start_login_session(
    request: Request, session: SessionDep, base_url: BaseUrlDep
) -> JSONResponse:
    """Begin a login, returning a token to poll and a page to send the user to.

    Upstream authenticates the user in a browser against zotero.org. altero's
    page is the web interface's confirmation screen when that is built, and
    otherwise explains how to approve the login from the command line.
    """
    body: dict[str, Any] = {}
    if await request.body():
        body = await read_json(request)

    user_id = body.get("userID") if isinstance(body, dict) else None
    # The desktop sends the number it synced as, if any. Anything else -- text,
    # a float, a boolean, past what an id column holds -- names nobody, and the
    # request is anyone's to make, so it stops here rather than at the database.
    if user_id is not None and (
        isinstance(user_id, bool) or not isinstance(user_id, int) or not 0 < user_id <= MAX_ID
    ):
        raise InvalidInputError("Invalid 'userID'")
    login = await login_service.start_session(
        session,
        user_id,
        # Shown on the page that approves it, for whoever is sent its link.
        address=request.client.host if request.client else "",
        user_agent=request.headers.get("user-agent", ""),
    )

    return JSONResponse(
        {
            "sessionToken": login.token,
            # With a query, as upstream's `login?session=<token>` has: the
            # Android application appends `&app=1` to the string, which on a
            # URL with no query lands in the path and names no page at all.
            "loginURL": f"{base_url}/keys/sessions/{login.token}/login?session={login.token}",
        },
        status_code=201,
    )


@router.get("/keys/sessions/{token}/login")
async def login_session_page(token: str, session: SessionDep) -> Response:
    """Send the user where the login can be approved.

    The client opens this in a browser. With the web interface built that is
    the confirmation screen; without it there is nowhere to send them, so the
    command line instructions stand -- the API is fully usable in that state
    and a redirect to a 503 would be worse than a sentence they can act on.
    """
    await login_service.get_session(session, token)

    if is_built():
        # The token goes on after #, which the browser keeps to itself: the
        # page sends it in request bodies, so it reaches no further access log.
        return RedirectResponse(f"{MOUNT_PATH}/link#token={token}", status_code=303)

    return PlainTextResponse(
        "Approve this login from the command line on the server:\n\n"
        f"    altero login approve {token} <username>\n\n"
        "The client is waiting and will continue once you have.\n"
    )


@router.get("/keys/sessions/{token}")
async def poll_login_session(token: str, session: SessionDep) -> JSONResponse:
    """Report whether a login has been approved yet."""
    try:
        login = await login_service.get_session(session, token)
    except login_service.SessionExpiredError as error:
        # The client distinguishes an expired session from a missing one.
        return JSONResponse({"error": error.message}, status_code=410)

    return JSONResponse(await login_service.render(session, login))


@router.delete("/keys/sessions/{token}", status_code=204)
async def cancel_login_session(token: str, session: SessionDep) -> Response:
    """Abandon a login the user backed out of."""
    await login_service.cancel_session(session, token)
    return Response(status_code=204)


async def _named_key(session: AsyncSession, key: str, missing: str) -> ApiKey:
    """Return the key a path names, which is credential enough, as upstream has it.

    Whoever can name a key can already present it. A suspended account's key
    is refused as it would be anywhere else.
    """
    row = await session.scalar(select(ApiKey).where(ApiKey.key == key))
    if row is None:
        raise NotFoundError(missing.format(key=key))
    return row


@router.get("/keys/{key}")
async def get_key(key: str, session: SessionDep) -> dict[str, Any]:
    """Return the access granted by an API key."""
    row = await _named_key(session, key, "Key '{key}' not found")
    if (await auth.get_user(session, row.user_id)).disabled_at is not None:
        raise ForbiddenError("This account has been suspended")

    return await _key_payload(session, row)


@router.delete("/keys/{key}", status_code=204)
async def delete_key(key: str, session: SessionDep) -> Response:
    """Revoke an API key, as ``DELETE /keys/current`` does the one presented."""
    row = await _named_key(session, key, "Key '{key}' does not exist")
    await session.delete(row)
    streaming.note_access_change(session.sync_session, row.user_id)
    await session.commit()
    return Response(status_code=204)
