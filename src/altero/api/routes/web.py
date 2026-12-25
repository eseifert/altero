"""Endpoints for the web interface.

Everything here is under ``/web`` and authenticates with a cookie. Nothing here
is reachable with an API key, and nothing outside here is reachable with a
cookie -- see ``TestTheV3ApiIsUntouched`` in ``tests/test_web_routes.py``. Two
credentials for one endpoint would mean the browser attaching one of them to
whatever request a third party could provoke, with the whole sync protocol
behind it.

Cross-site request forgery is handled by double submission: a readable cookie
holding a random token, which the client echoes in a header. A page on another
origin can cause the browser to send the cookie but cannot read it, so it
cannot produce the header. ``SameSite=Lax`` already stops the simple version of
that attack; the token is what remains when the attacker is on a sibling
subdomain, where SameSite does not help.
"""

import logging
import secrets
from dataclasses import replace
from datetime import timedelta
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.background import BackgroundTask
from starlette.requests import Request
from starlette.responses import Response

from altero import API_VERSION, __version__
from altero.api import cookies
from altero.api.deps import SessionDep
from altero.api.jsonbody import JsonRoute
from altero.api.jsonresponse import JSONResponse
from altero.api.local_auth import SsoOnlyDep, require_local_auth
from altero.errors import ForbiddenError, InvalidInputError, RegistrationLimitError
from altero.models import User, WebSession
from altero.services import (
    account,
    emailverify,
    identityproviders,
    logincodes,
    passwordreset,
    passwords,
    registrationlimits,
    registrationpolicy,
    webauth,
    websessions,
)
from altero.services.mail import Message
from altero.services.passwordreset import LIFETIME_HOURS

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/web", tags=["web"], route_class=JsonRoute)

#: Holds the session token. Not readable by script: it is the credential.
SESSION_COOKIE = "altero_session"

#: Holds the CSRF token. Readable by script on purpose -- the client has to be
#: able to copy it into a header.
CSRF_COOKIE = "altero_csrf"

CSRF_HEADER = "X-CSRF-Token"


#: Confirmation mail in an hour for accounts registered from one address:
#: enough for a class signing up behind one router.
NEWCOMER_BUDGET = registrationlimits.Budget(
    "registration-confirm-address", "", 30, timedelta(hours=1)
)


def _client_address(request: Request) -> str:
    # Proxy headers are interpreted by uvicorn only for explicitly trusted
    # peers. Never read X-Forwarded-For here: it would let callers buy budgets.
    return request.client.host if request.client else "unknown"


class Credentials(BaseModel):
    username: str
    password: str


class Registration(Credentials):
    email: str
    display_name: str = Field(default="", alias="displayName")
    #: The token of the invitation that brought the person here, when one did.
    invitation: str | None = None


class Code(BaseModel):
    code: str


class Token(BaseModel):
    token: str


class Factor(BaseModel):
    factor: str


def _serialise(user: User) -> dict:
    """Return the user as the browser client consumes it."""
    return {
        "id": user.id,
        "username": user.username,
        "displayName": user.display_name,
        "email": user.email,
        "emailVerified": user.email_verified is not None,
        # Null means "follow the browser" rather than "unset", so it is sent as
        # null rather than filled in with a default the account did not choose.
        "language": user.language,
        "timeZone": user.time_zone,
        # Who may read this account's profile page. Reported to the account
        # itself and to nobody else -- see altero/api/routes/webprofile.py.
        "profileVisibility": user.profile_visibility.value,
        # Whether this account administers the instance. The interface shows
        # the administration screens from this alone; every route behind them
        # checks it again for itself.
        "administrator": user.administrator,
    }


def reset_link(request: Request, token: str) -> str:
    """Return the configured URL, or a local path, for a password-reset link.

    Built the same way as the confirmation link below, and public because it is
    the administration screens that issue one -- see
    `api/routes/webadmin.py`.
    """
    # Never trust Host for a credential-bearing link. Without SMTP, a local
    # administrator can open this relative path on the instance itself. The
    # token goes in the fragment, which no browser sends, so that it reaches
    # the server only in a request body and never an access log.
    base = request.app.state.settings.public_url.rstrip("/")
    return f"{base}/app/reset#token={quote(token)}"


def _verification_link(request: Request, token: str) -> str:
    """Return the configured URL, or a local path, for a confirmation link.

    Uses only the configured public URL. Without SMTP this is a relative path
    in the local log; outgoing mail requires a public URL at startup. The token
    is in the fragment, as in :func:`reset_link`.
    """
    base = request.app.state.settings.public_url.rstrip("/")
    return f"{base}/app/verify#token={quote(token)}"


async def _send_verification(
    request: Request, session: AsyncSession, user: User, address: str | None = None
) -> None:
    """Issue a confirmation for ``address`` and try to deliver it.

    Failure to send is deliberately not failure to register. With no relay
    configured the link is written to the log instead, which is how the owner
    of a fresh container finishes signing up.
    """
    email = address or user.email or ""
    token = await emailverify.issue(session, user, email)
    link = _verification_link(request, token)
    await request.app.state.mailer.send(
        Message(
            to=email,
            subject="Confirm your email address for altero",
            body=(
                f"Hello {user.display_name or user.username},\n\n"
                "Confirm this address to receive security notifications and "
                "invitations from this altero server:\n\n"
                f"    {link}\n\n"
                f"The link is good for {emailverify.LIFETIME_HOURS} hours. "
                "Your account already works without it.\n"
            ),
        )
    )


async def _may_mail_newcomer(request: Request, session: AsyncSession, user: User) -> bool:
    """Spend one confirmation mail for a new account, or say there is none left.

    Where anybody may register, anybody may have mail sent to an address of
    their choosing. An account made past the limit works all the same, and can
    ask for the mail again from its settings.
    """
    try:
        await registrationlimits.reserve(
            session,
            replace(NEWCOMER_BUDGET, value=_client_address(request)),
            registrationlimits.Budget(
                "registration-confirm-instance",
                "",
                request.app.state.settings.registration_global_limit,
                timedelta(hours=1),
            ),
            replace(emailverify.ADDRESS_BUDGET, value=user.email or ""),
        )
    except RegistrationLimitError:
        logger.warning("Too many registrations; no confirmation mail sent to a new account")
        # The refusal rolled back, and the answer still describes this account.
        await session.refresh(user)
        return False
    return True


def _is_secure(request: Request) -> bool:
    """Return whether cookies may carry the ``Secure`` flag.

    Set from the scheme the request actually arrived on, because marking a
    cookie Secure over plain HTTP means the browser discards it and nobody can
    sign in at all -- which is the state a developer on localhost would hit.
    """
    return cookies.secure(request)


def _set_session_cookies(response: Response, request: Request, token: str) -> None:
    """Attach the session and CSRF cookies to ``response``."""
    secure = _is_secure(request)
    response.set_cookie(
        SESSION_COOKIE,
        token,
        httponly=True,
        secure=secure,
        samesite="lax",
        max_age=websessions.LIFETIME_DAYS * 24 * 60 * 60,
        path="/",
    )
    response.set_cookie(
        CSRF_COOKIE,
        secrets.token_urlsafe(32),
        httponly=False,
        secure=secure,
        samesite="lax",
        max_age=websessions.LIFETIME_DAYS * 24 * 60 * 60,
        path="/",
    )


def clear_session_cookies(response: Response) -> None:
    """Drop the credential, keep the CSRF token.

    The token is a random per-browser value that authenticates nothing; what it
    does is let the client prove a request came from a page that could read it.
    Clearing it would leave the browser unable to produce a matching pair, so
    the next unsafe request -- including signing out again after the session
    had already gone -- would be refused rather than answered.
    """
    response.delete_cookie(SESSION_COOKIE, path="/")


async def get_current_session(
    request: Request, session: SessionDep, sso_only: SsoOnlyDep
) -> WebSession:
    """Return the session the cookie identifies, whatever state it is in."""
    record = await websessions.lookup(session, request.cookies.get(SESSION_COOKIE))
    if record is None or (sso_only and not record.sso_authenticated):
        raise HTTPException(status_code=401, detail="Not signed in")
    return record


PendingSessionDep = Annotated[WebSession, Depends(get_current_session)]


async def get_authenticated_session(record: PendingSessionDep) -> WebSession:
    """Return the session, requiring that every factor has been cleared."""
    if not websessions.is_authenticated(record):
        raise HTTPException(status_code=401, detail="A second factor is still required")
    return record


AuthenticatedDep = Annotated[WebSession, Depends(get_authenticated_session)]


async def get_current_user(record: AuthenticatedDep, session: SessionDep) -> User:
    user = await session.get(User, record.user_id)
    if user is None:  # pragma: no cover - a session outlives its user only if deleted
        raise HTTPException(status_code=401, detail="Not signed in")
    return user


CurrentUserDep = Annotated[User, Depends(get_current_user)]


async def get_viewer(request: Request, session: SessionDep, sso_only: SsoOnlyDep) -> User | None:
    """Return who is signed in, or ``None``, without refusing anybody.

    For the pages that are readable by strangers -- a profile and the
    publications on it -- where being signed in changes what may be seen but
    not whether the request is answered. Everything else takes
    :data:`CurrentUserDep`, which refuses.

    A session part-way through a second factor counts as nobody: it holds a
    real cookie and has not finished proving whose it is.
    """
    record = await websessions.lookup(session, request.cookies.get(SESSION_COOKIE))
    if (
        record is None
        or not websessions.is_authenticated(record)
        or (sso_only and not record.sso_authenticated)
    ):
        return None
    return await session.get(User, record.user_id)


ViewerDep = Annotated[User | None, Depends(get_viewer)]


def require_csrf(request: Request) -> None:
    """Refuse an unsafe request whose header does not match its cookie."""
    cookie = request.cookies.get(CSRF_COOKIE)
    header = request.headers.get(CSRF_HEADER)
    if (
        not cookie
        or not header
        or not cookie.isascii()
        or not header.isascii()
        or not secrets.compare_digest(cookie, header)
    ):
        raise HTTPException(status_code=403, detail="Missing or invalid CSRF token")


CsrfDep = Annotated[None, Depends(require_csrf)]


@router.get("/config")
async def read_config(request: Request, session: SessionDep, sso_only: SsoOnlyDep) -> Response:
    """Public facts the sign-in page needs before anyone has signed in.

    Whether registration is open decides if the page offers a register link at
    all; getting this wrong either hides the only way in to a fresh instance or
    advertises one that will be refused. It reports the general case: somebody
    holding an invitation may register on an instance that answers ``false``
    here, and reaches the form through the link in it rather than through this.
    """
    return JSONResponse(
        {
            "version": __version__,
            "apiVersion": API_VERSION,
            "ssoOnly": sso_only,
            "registrationOpen": not sso_only
            and await webauth.registration_open(
                session, allow=request.app.state.settings.open_registration
            ),
            # Whether the form the visitor is about to see is the one that
            # claims the instance. The two are different sentences, and the
            # page cannot tell them apart from `registrationOpen` alone.
            "firstAccount": await webauth.no_accounts_yet(session),
            "secondFactors": [] if sso_only else ["totp", "email", "webauthn"],
            # Whether the sign-in page should offer "use a passkey". A passkey
            # is bound to the address it was made at, so an instance with no
            # public URL configured cannot have one -- and a button that always
            # failed would be worse than none.
            "passkeysAvailable": not sso_only and _passkeys_available(request),
            # Whether the sign-in page offers "forgotten your password?" at
            # all. Reported rather than assumed, so an instance that has no
            # relay does not show a form that can only ever answer 202 and
            # send nothing.
            "passwordResetOpen": _reset_allowed(request),
            "passwordMinimumLength": request.app.state.settings.password_min_length,
            "registrationApproval": request.app.state.settings.registration_approval,
            "registrationDomains": request.app.state.settings.registration_domains,
            # The directories this instance accepts a sign-in from, so the
            # page can draw a button per provider. Three fields each and
            # nothing about how any of them is configured -- this answers to
            # anybody who loads the page.
            "providers": [
                identityproviders.public(entry)
                for entry in await identityproviders.list_enabled(session)
            ],
        }
    )


@router.post("/auth/register", status_code=201, dependencies=[Depends(require_local_auth)])
async def register(session: SessionDep, request: Request, body: Registration) -> Response:
    """Create the first account, or another if registration has been opened."""
    user = await webauth.register(
        session,
        username=body.username,
        password=body.password,
        email=body.email,
        display_name=body.display_name,
        allow_registration=request.app.state.settings.open_registration,
        password_policy=passwords.PasswordPolicy.from_settings(request.app.state.settings),
        approval_required=request.app.state.settings.registration_approval,
        invitation_token=body.invitation,
    )
    if await _may_mail_newcomer(request, session, user):
        await _send_verification(request, session, user)
    token, _ = await websessions.create(
        session, user, user_agent=request.headers.get("user-agent", "")
    )
    response = JSONResponse({"user": _serialise(user), "needsFactor": None}, status_code=201)
    _set_session_cookies(response, request, token)
    return response


@router.post("/auth/login", dependencies=[Depends(require_local_auth)])
async def login(session: SessionDep, request: Request, body: Credentials) -> Response:
    """Check a password and open a session, which may still want a factor."""
    try:
        result = await webauth.login(
            session,
            username=body.username,
            password=body.password,
            user_agent=request.headers.get("user-agent", ""),
            address=_client_address(request),
        )
    except ForbiddenError as error:
        # 401 rather than the 403 the domain error maps to: the credential was
        # wrong, not insufficient, and the browser client tells those apart.
        raise HTTPException(status_code=401, detail=error.message) from error

    user = await session.get(User, result.session.user_id)
    assert user is not None

    # Sent from the route rather than from `webauth.login`, which takes a
    # session and plain values and has no business knowing about a mail relay.
    if result.needs_factor == "email":
        await _send_login_code(request, session, result.session)

    payload = {
        "user": _serialise(user) if result.needs_factor is None else None,
        "needsFactor": result.needs_factor,
        # The other ways this account could finish signing in, so the screen
        # can offer them. Disclosed only to somebody who has already produced
        # the password.
        "alternativeFactors": await webauth.alternative_factors(session, user, result.needs_factor),
    }
    response = JSONResponse(payload)
    _set_session_cookies(response, request, result.token)
    return response


@router.post("/auth/totp", dependencies=[Depends(require_local_auth)])
async def submit_totp(
    request: Request,
    session: SessionDep,
    record: PendingSessionDep,
    body: Annotated[Code, Body()],
    _csrf: CsrfDep,
) -> Response:
    """Clear an outstanding TOTP factor on the current session."""
    try:
        await webauth.complete_totp(session, record, body.code, address=_client_address(request))
    except ForbiddenError as error:
        raise HTTPException(status_code=401, detail=error.message) from error

    user = await session.get(User, record.user_id)
    assert user is not None
    return JSONResponse({"user": _serialise(user), "needsFactor": None})


async def _send_login_code(request: Request, session: SessionDep, record: WebSession) -> None:
    """Make a code for this pending sign-in and mail it.

    Failure to deliver is not reported: whoever is waiting cannot do anything
    about a relay that is down, and saying so on the sign-in screen would tell
    a caller which accounts take a code by mail.

    Nor is a refusal by the account's budget, which keeps somebody who has the
    password from filling the mailbox. No code is made then, so that the last
    one mailed goes on working.
    """
    user = await session.get(User, record.user_id)
    assert user is not None
    if request.app.state.code_limiter.check(str(user.id)) is not None:
        return
    # Enrolling the factor requires a confirmed address, and confirming one
    # sets it, so there is always somewhere to send by the time this runs.
    assert user.email is not None

    code = await logincodes.issue(session, record)
    await request.app.state.mailer.send(
        Message(
            to=user.email,
            subject=f"{code} is your altero sign-in code",
            body=(
                f"Hello {user.display_name or user.username},\n\n"
                f"Your sign-in code is {code}\n\n"
                f"It works for {logincodes.LIFETIME_MINUTES} minutes, once, and "
                "only in the browser that asked for it.\n\n"
                "If you were not signing in, somebody else knows your password. "
                "Change it, and tell whoever runs this server.\n"
            ),
        )
    )


@router.post("/auth/code", dependencies=[Depends(require_local_auth)])
async def submit_login_code(
    request: Request,
    session: SessionDep,
    record: PendingSessionDep,
    body: Annotated[Code, Body()],
    _csrf: CsrfDep,
) -> Response:
    """Clear an outstanding emailed code on the current session."""
    try:
        await webauth.complete_email_code(
            session, record, body.code, address=_client_address(request)
        )
    except ForbiddenError as error:
        raise HTTPException(status_code=401, detail=error.message) from error

    user = await session.get(User, record.user_id)
    assert user is not None
    return JSONResponse({"user": _serialise(user), "needsFactor": None})


@router.post("/auth/code/resend", status_code=202, dependencies=[Depends(require_local_auth)])
async def resend_login_code(
    request: Request, session: SessionDep, record: PendingSessionDep, _csrf: CsrfDep
) -> Response:
    """Send another code, replacing the one before it.

    202 whether or not anything went, like the other resend on this router. The
    previous code stops working, which is deliberate: two live codes double
    what somebody who intercepted the mail has to work with.
    """
    if record.pending_factor == "email":
        await _send_login_code(request, session, record)
    return Response(status_code=202)


@router.post("/auth/factor", dependencies=[Depends(require_local_auth)])
async def choose_factor(
    request: Request,
    session: SessionDep,
    record: PendingSessionDep,
    body: Annotated[Factor, Body()],
    _csrf: CsrfDep,
) -> Response:
    """Present a different factor of the same account instead.

    The answer to a lost phone. Without it, an account with an authenticator it
    can no longer reach has exactly one way back in, which is to find whoever
    runs the server -- fine on an instance of six people and poor on one of six
    hundred.
    """
    try:
        await webauth.switch_factor(session, record, body.factor)
    except ForbiddenError as error:
        raise HTTPException(status_code=401, detail=error.message) from error

    if record.pending_factor == "email":
        await _send_login_code(request, session, record)
    return JSONResponse({"needsFactor": record.pending_factor, "alternativeFactors": []})


class AddressChange(BaseModel):
    email: str


@router.post("/auth/verify", dependencies=[Depends(require_local_auth)])
async def verify_email(
    request: Request, session: SessionDep, body: Annotated[Token, Body()]
) -> Response:
    """Confirm an address from the token in a link.

    Deliberately needs no session and no CSRF token: the link is followed in
    whatever browser happens to be open, frequently not the one that
    registered, and the token in it is the whole credential.
    """
    user = await account.confirm_email(
        session,
        body.token,
        registration_policy=registrationpolicy.configured(request.app.state.settings),
        notify=request.app.state.mailer.send,
    )
    return JSONResponse({"user": _serialise(user)})


class NewPassword(Token):
    password: str
    #: Also remove API keys, passkeys, connected accounts and applications.
    revoke_credentials: bool = Field(default=False, alias="revokeCredentials")


class ForgottenPassword(BaseModel):
    email: str


def _passkeys_available(request: Request) -> bool:
    """Return whether this deployment can hold a passkey at all.

    It takes a configured public URL: a passkey is bound to the host it was
    enrolled under, and guessing that from whatever request arrived would mean
    a passkey made behind a proxy quietly stops working.
    """
    from altero.services import passkeys as passkey_service

    try:
        passkey_service.relying_party(request.app.state.settings.public_url)
    except InvalidInputError:
        return False
    return True


def _reset_allowed(request: Request) -> bool:
    """Return whether this deployment offers a self-service reset at all.

    The operator must enable it, configure a public URL and supply a relay.
    Without a relay the message is written to the log, which is
    the right fallback for a confirmation somebody is waiting for and the
    wrong one entirely for a credential -- anybody who can read the log could
    then take any account on the instance.
    """
    settings = request.app.state.settings
    return bool(
        not settings.sso_only
        and settings.password_reset
        and settings.smtp_url
        and settings.public_url
    )


@router.post("/auth/forgot", status_code=202)
async def forgot_password(request: Request, body: Annotated[ForgottenPassword, Body()]) -> Response:
    """Send a link to set a new password, if this address has an account.

    **202 whatever happens**, and deliberately so. A response that told a
    caller whether anything was sent would answer "does this person have an
    account here", one address at a time, to anybody who asked -- and the
    people most likely to ask are not the ones who forgot a password. The same
    silence covers a closed instance, an unknown address, an unconfirmed one,
    a suspended account and a relay that is down.

    No session and no CSRF token: whoever is looking at this form is by
    definition not signed in, and there is nothing to forge -- the request
    grants nothing and the link goes to the address on the account rather than
    anywhere the caller named.

    The rate limit is the account's rather than the caller's, because the thing
    worth bounding is how much mail one mailbox can be made to receive; a limit
    on the sender would be evaded by the same botnet that made it necessary.
    Nothing is counted for an address no account holds: anybody can name any
    number of those, and remembering them filled the server's memory.
    """
    if not _reset_allowed(request):
        return Response(status_code=202)

    # Everything after this happens once the answer has gone: looking the
    # address up, making a link and waiting for the relay all take longer when
    # there is an account, and the time an answer took would say what its
    # status code does not.
    return Response(status_code=202, background=BackgroundTask(_send_reset, request, body.email))


async def _send_reset(request: Request, email: str) -> None:
    """Make a reset link for ``email``, if it has an account, and mail it.

    On a session of its own, as the request's has been closed by now. The
    mailer logs a delivery that fails.
    """
    limiter = request.app.state.reset_limiter
    async with request.app.state.database.session_factory() as session:
        issued = await passwordreset.self_service(
            session, email, admit=lambda user: limiter.check(str(user.id)) is None
        )
    if issued is None:
        return

    user, token = issued
    assert user.email is not None
    await request.app.state.mailer.send(
        Message(
            to=user.email,
            subject="Set a new password for altero",
            body=(
                f"Hello {user.display_name or user.username},\n\n"
                "Somebody asked to set a new password for the altero account "
                f"'{user.username}'. If it was you, follow this link:\n\n"
                f"    {reset_link(request, token)}\n\n"
                f"The link is good for {LIFETIME_HOURS} hours and can be used "
                "once. Every browser signed in to the account will be signed "
                "out when it is used.\n\n"
                "If it was not you, there is nothing to do: your password has "
                "not changed and this link is the only thing that was made.\n"
            ),
        )
    )


@router.post("/auth/reset/lookup", dependencies=[Depends(require_local_auth)])
async def read_reset(session: SessionDep, body: Annotated[Token, Body()]) -> Response:
    """Say whose password a link is about to set, before asking for one.

    Needs no session and no CSRF token, like the confirmation link: it is
    followed in whatever browser is open, and the token is the whole
    credential. What it discloses is the username the link was issued for,
    which whoever holds the link was told anyway. A POST only so that the
    token travels in the body rather than in a logged address.
    """
    user = await passwordreset.resolve(session, body.token)
    return JSONResponse({"username": user.username, "displayName": user.display_name})


@router.post("/auth/reset", dependencies=[Depends(require_local_auth)])
async def complete_reset(
    request: Request, session: SessionDep, body: Annotated[NewPassword, Body()]
) -> Response:
    """Set a password from a link an administrator issued.

    The token is checked first and spent only once the new password has been
    validated, so a password too short to be accepted does not cost somebody
    their only way in.

    Every other session of that account ends, and the owner is told, because
    this goes through the same `set_password` a change in settings does.
    """
    user = await passwordreset.resolve(session, body.token)
    policy = passwords.PasswordPolicy.from_settings(request.app.state.settings)
    passwords.validate_password(body.password, policy=policy)

    await passwordreset.consume(session, body.token)
    await webauth.set_password(
        session,
        user,
        body.password,
        policy=policy,
        notify=request.app.state.mailer.send,
        revoke_credentials=body.revoke_credentials,
    )
    return JSONResponse({"username": user.username})


@router.post("/auth/verify/resend", status_code=202, dependencies=[Depends(require_local_auth)])
async def resend_verification(
    request: Request, session: SessionDep, user: CurrentUserDep, _csrf: CsrfDep
) -> Response:
    """Send the confirmation again, to the address already on the account.

    202 whether or not anything was sent. Reporting delivery would tell a
    caller whether this address is already confirmed, and there is nothing the
    user can do about a relay that is down anyway -- or, for the same reason,
    about an address that has had its day's confirmation mail.
    """
    if user.email and user.email_verified is None:
        try:
            await emailverify.reserve_mail(session, user=user, email=user.email)
        except RegistrationLimitError:
            return Response(status_code=202)
        await _send_verification(request, session, user)
    return Response(status_code=202)


@router.get("/auth/session")
async def read_session(user: CurrentUserDep) -> Response:
    """Report who the cookie signs in, for the client to restore its state."""
    return JSONResponse({"user": _serialise(user)})


@router.post("/auth/logout", status_code=204)
async def logout(session: SessionDep, request: Request, _csrf: CsrfDep) -> Response:
    """End the current session.

    Answers 204 whether or not there was one to end, so that a client whose
    session already expired is not made to handle a failure on its way out.
    """
    record = await websessions.lookup(session, request.cookies.get(SESSION_COOKIE))
    if record is not None:
        await websessions.revoke(session, record)

    response = Response(status_code=204)
    clear_session_cookies(response)
    return response
