"""Linking a Zotero desktop client, from the browser.

The client starts a login session, opens ``loginURL`` in a browser and polls
until somebody has approved it. Upstream that page is zotero.org's own sign-in;
here it is this interface.

What gets handed over is a full-access API key -- a credential that reads and
writes every library the account can reach, and that outlives the browser
session entirely. That is a larger grant than signing in to read one's own
library, which is why approving takes a fresh proof rather than trusting the
cookie: otherwise anyone who could get a signed-in person to open a link they
prepared would walk away with a permanent key. The proof is the password, or for
an account that has none, a recent trip back through its identity provider --
see :mod:`altero.services.reauth`. The CSRF token stops the page being submitted
from elsewhere; the proof stops the link being useful even if it is opened.

Declining takes no proof. Refusing to grant something should never be harder
than granting it.
"""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Body, HTTPException
from pydantic import BaseModel, Field
from starlette.requests import Request
from starlette.responses import Response

from altero.api.deps import SessionDep
from altero.api.jsonbody import JsonRoute
from altero.api.jsonresponse import JSONResponse
from altero.api.local_auth import SsoOnlyDep
from altero.api.routes.web import AuthenticatedDep, CsrfDep, CurrentUserDep
from altero.errors import InvalidInputError, NotFoundError
from altero.models import LoginSession, User
from altero.services import account, admin
from altero.services import login as login_service

router = APIRouter(prefix="/web", tags=["web"], route_class=JsonRoute)


class LinkToken(BaseModel):
    """The session token, sent in a body rather than an address, which would
    leave it in every access log on the way."""

    token: str


class Approval(LinkToken):
    current_password: str | None = Field(default=None, alias="currentPassword")


async def _pending(session: SessionDep, token: str) -> LoginSession:
    """Return the session, translating the service's errors into HTTP ones."""
    try:
        return await login_service.get_session(session, token)
    except NotFoundError as missing:
        # Covers expiry too: SessionExpiredError is a NotFoundError, and an
        # expired session is gone as far as this flow is concerned.
        raise HTTPException(status_code=404, detail=missing.message) from missing


def _seconds_left(record: LoginSession) -> int:
    elapsed = datetime.now(UTC).replace(tzinfo=None) - record.created
    remaining = login_service.SESSION_LIFETIME_MINUTES * 60 - int(elapsed.total_seconds())
    return max(0, remaining)


async def _refusal(session: SessionDep, record: LoginSession, user: User) -> str | None:
    """Return why this person cannot approve this session, or ``None``.

    Worked out before anything is granted so the page can explain itself,
    rather than letting the attempt fail at the end with a bare error.
    """
    if record.status != login_service.PENDING:
        return f"This request has already been {record.status}."

    if record.requested_user_id is not None and record.requested_user_id != user.id:
        # The client said which account it expects. Handing it another user's
        # key makes the desktop application see a changed userID, offer to
        # reset its data directory and quit -- so it is refused here rather
        # than turned into a support request.
        expected = await session.get(User, record.requested_user_id)
        if expected is not None:
            return f"This request is for the account “{expected.username}”, not for yours."

        # Nothing here has that number, which is what a Zotero data directory
        # that has already synced somewhere else -- zotero.org, usually --
        # sends. "Not for yours" would name an owner who does not exist and
        # leave the way out unsaid, which is how this arrives as a support
        # request rather than as something the reader can act on.
        return (
            f"This Zotero profile last synced as user {record.requested_user_id}, which is "
            "not an account on this server. Either create the account with "
            f"“altero user add <name> --id {record.requested_user_id}”, or link from a "
            "Zotero data directory that has never synced."
        )

    return None


@router.post("/link/lookup")
async def read_link_request(
    request: Request,
    session: SessionDep,
    user: CurrentUserDep,
    body: Annotated[LinkToken, Body()],
) -> Response:
    """Describe a pending client login, for the confirmation screen.

    Including when and from where it was started. Anybody can start one and
    send its link to somebody signed in here, so the screen says what it can
    to tell a request made on this person's own computer from somebody else's.
    A POST only so that the token travels in the body; it changes nothing.
    """
    record = await _pending(session, body.token)
    reason = await _refusal(session, record, user)
    here = request.client.host if request.client else ""

    return JSONResponse(
        {
            "status": record.status,
            "requestedUserId": record.requested_user_id,
            "expiresInSeconds": _seconds_left(record),
            "canApprove": reason is None,
            "reason": reason,
            "requested": record.created.isoformat() + "Z",
            "address": record.address,
            "userAgent": record.user_agent,
            "sameAddress": bool(record.address) and record.address == here,
        }
    )


@router.post("/link/approve", status_code=204)
async def approve_link_request(
    request: Request,
    sso_only: SsoOnlyDep,
    session: SessionDep,
    user: CurrentUserDep,
    browser: AuthenticatedDep,
    body: Annotated[Approval, Body()],
    _csrf: CsrfDep,
) -> Response:
    """Issue a key for this account and complete the client's login."""
    record = await _pending(session, body.token)

    await account.require_proof(
        session, user, browser, password=body.current_password, sso_only=sso_only
    )

    reason = await _refusal(session, record, user)
    if reason is not None:
        raise InvalidInputError(reason)

    # Full access, including groups: this is the credential the desktop
    # application syncs with, and a key that omitted group libraries would
    # present as a server that had lost them.
    api_key = await admin.create_api_key(
        session,
        username=user.username,
        name=login_service.KEY_NAME,
        read=True,
        write=True,
        notes=True,
        files=True,
        all_groups_read=True,
        all_groups_write=True,
        # Kept only if the login is still there to be completed with it.
        commit=False,
    )
    await login_service.approve_session(
        session, body.token, api_key, notify=request.app.state.mailer.send
    )
    return Response(status_code=204)


@router.post("/link/deny", status_code=204)
async def deny_link_request(
    session: SessionDep, user: CurrentUserDep, body: Annotated[LinkToken, Body()], _csrf: CsrfDep
) -> Response:
    """Refuse the request, so the client stops waiting instead of timing out."""
    await _pending(session, body.token)
    await login_service.cancel_session(session, body.token)
    return Response(status_code=204)
