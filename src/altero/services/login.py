"""Login sessions for the desktop client.

The client starts a session, opens the returned URL for the user to
authenticate, and polls until the session reports a key. Upstream authenticates
in a browser against zotero.org; here a session is approved from the command
line against a key that was already provisioned there.

The web interface added passwords and browser sessions, but deliberately does
not approve these: issuing a desktop client a full-access API key because
somebody is signed in to a browser tab is a decision of its own, and it has not
been taken.
"""

import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import ColumnElement, delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from altero.errors import ConflictError, InvalidInputError, NotFoundError
from altero.models import ApiKey, LoginSession, User
from altero.services import streaming
from altero.services.webauth import Notifier, notify_security

#: How long a client may take to complete a login before the session expires.
SESSION_LIFETIME_MINUTES = 30

#: Length of a session token.
TOKEN_LENGTH = 32

#: What a key issued by either approval path is called, so it is
#: recognisable in a list of keys.
KEY_NAME = "Zotero client"

PENDING = "pending"
COMPLETED = "completed"
CANCELLED = "cancelled"


class SessionExpiredError(NotFoundError):
    """The session existed but is too old to complete.

    Distinct from a missing session because the client tells the user something
    different for each.
    """


def _cutoff(now: datetime | None = None) -> datetime:
    """Return when a session still alive now was started at the earliest."""
    now = now or datetime.now(UTC).replace(tzinfo=None)
    return now - timedelta(minutes=SESSION_LIFETIME_MINUTES)


def expired(now: datetime | None = None) -> ColumnElement[bool]:
    """Select the sessions past their lifetime, for the retention sweep."""
    return LoginSession.created < _cutoff(now)


async def start_session(
    session: AsyncSession,
    user_id: int | None = None,
    *,
    address: str = "",
    user_agent: str = "",
) -> LoginSession:
    """Create a pending login session.

    ``address`` and ``user_agent`` describe whoever started it, so that the
    page approving it can say so; they go with the session.
    """
    # Sessions are short-lived, so clearing the stale ones here keeps the table
    # bounded without a scheduled job.
    await session.execute(delete(LoginSession).where(expired()))

    login = LoginSession(
        token=secrets.token_urlsafe(TOKEN_LENGTH)[:TOKEN_LENGTH],
        status=PENDING,
        requested_user_id=user_id,
        address=address[:45],
        user_agent=user_agent[:255],
    )
    session.add(login)
    await session.commit()
    return login


async def get_session(session: AsyncSession, token: str) -> LoginSession:
    """Return a session by token, reporting a stale one as expired."""
    login = await session.get(LoginSession, token)
    if login is None:
        raise NotFoundError("Login session not found")
    # Whatever its status, as upstream has it: a completed session hands its key
    # to whoever holds the token, and the token sits in URLs -- the login page's,
    # the browser's history, a proxy's access log. The client has its key within
    # seconds of approval, so the session need not outlive its lifetime.
    if login.created < _cutoff():
        raise SessionExpiredError("Login session expired")
    return login


def _announce(token: str, event: str, payload: dict[str, object]) -> None:
    """Tell the waiting client, rather than leaving it to its next poll.

    Published after the commit, like every other event: a client told a login
    had completed and then finding the session still pending would be worse
    than waiting the three seconds. It reaches only clients attached to this
    process, so an approval from `altero login approve` -- a process of its
    own -- announces to nobody and the client's poll finishes the job, which
    is what happened before this existed.
    """
    streaming.broker.publish(
        streaming.LoginResolved(
            topic=streaming.topic_for_login(token), event=event, payload=dict(payload)
        )
    )


async def approve_session(
    session: AsyncSession,
    token: str,
    api_key: ApiKey,
    *,
    notify: Notifier | None = None,
) -> LoginSession:
    """Complete a session, handing the client ``api_key``.

    The key's owner is told, with where the request came from: the key keeps
    working after the password is changed, and the request may have been
    somebody else's.
    """
    login = await get_session(session, token)
    if login.status != PENDING:
        raise InvalidInputError(f"Login session is already {login.status}")

    if login.requested_user_id is not None and login.requested_user_id != api_key.user_id:
        # The client said which account it expects; handing it a different
        # user's key would silently attach the library to the wrong account.
        expected = await session.get(User, login.requested_user_id)
        if expected is None:
            # Nobody here has that number, which is what a Zotero data
            # directory that has synced somewhere else sends. The remedy is
            # named here as well as on the browser's page, this path having no
            # page to put it on.
            raise InvalidInputError(
                f"The client last synced as user {login.requested_user_id}, which is not "
                "an account on this server. Create it with "
                f"'altero user add <name> --id {login.requested_user_id}', or link from a "
                "Zotero data directory that has never synced."
            )
        raise InvalidInputError(
            f"Session expects user {login.requested_user_id} ({expected.username}), "
            f"but the key belongs to user {api_key.user_id}"
        )

    # Only where it is still pending: of two approvals at once, the second must
    # not replace the key the first has handed over.
    completed = await session.execute(
        update(LoginSession)
        .where(LoginSession.token == token, LoginSession.status == PENDING)
        .values(status=COMPLETED, api_key_id=api_key.id)
        .execution_options(synchronize_session="fetch")
    )
    if not getattr(completed, "rowcount", 0):
        await session.rollback()
        raise ConflictError("Login session already completed, expired, or cancelled")
    # The update leaves a column the object never held as it was: unset.
    await session.refresh(login)
    await session.commit()
    _announce(login.token, "loginComplete", await render(session, login))

    owner = await session.get(User, api_key.user_id)
    if owner is not None:
        await notify_security(
            owner,
            notify,
            subject="A Zotero client was connected to your altero account",
            body=(
                f"A Zotero client was given a key to the altero account '{owner.username}'. "
                f"It asked from {login.address or 'an unknown address'}"
                + (f", as '{login.user_agent}'" if login.user_agent else "")
                + ". The key keeps working until it is revoked, also after a "
                "password change.\n\n"
                "If this was not you, revoke the key under Settings, API keys, and "
                "change your password.\n"
            ),
        )
    return login


async def cancel_session(session: AsyncSession, token: str) -> None:
    """Mark a pending session cancelled, so the client stops waiting.

    Only a pending one, as upstream has it: a completed session has handed its
    key over already, and calling it cancelled -- or telling a client that
    has heard ``loginComplete`` that it was cancelled after all -- would leave
    the key valid behind a session that said otherwise. The status is changed
    only where it is still pending, so an approval committed in between is not
    overwritten either.
    """
    if await session.get(LoginSession, token) is None:
        raise NotFoundError("Login session not found")
    result = await session.execute(
        update(LoginSession)
        .where(
            LoginSession.token == token,
            LoginSession.status == PENDING,
            LoginSession.created >= _cutoff(),
        )
        .values(status=CANCELLED)
        .execution_options(synchronize_session="fetch")
    )
    await session.commit()
    if not getattr(result, "rowcount", 0):
        raise ConflictError("Login session already completed, expired, or cancelled")
    _announce(token, "loginCancelled", {"status": CANCELLED})


async def list_pending(session: AsyncSession) -> list[LoginSession]:
    """Return the sessions still waiting to be approved."""
    result = await session.scalars(
        select(LoginSession)
        .where(LoginSession.status == PENDING, LoginSession.created >= _cutoff())
        .order_by(LoginSession.created)
    )
    return list(result)


async def render(session: AsyncSession, login: LoginSession) -> dict[str, object]:
    """Return the poll response for a session.

    A completed session carries the key and the account it belongs to; the
    client refuses the response without all three.
    """
    if login.status != COMPLETED:
        return {"status": login.status}

    api_key = await session.get(ApiKey, login.api_key_id) if login.api_key_id else None
    if api_key is None:
        # The key has been revoked since, which clears the reference. A spent
        # session that can no longer hand anything over is a cancelled one.
        return {"status": CANCELLED}

    user = await session.get(User, api_key.user_id)
    return {
        "status": COMPLETED,
        "apiKey": api_key.key,
        "userID": api_key.user_id,
        "username": user.username if user else "",
        # Both of these are passed straight into the client's checkUser() --
        # see Zotero.Sync.Data.Local.checkUser, called with (userID, username,
        # displayName, emails) -- and altero was sending neither.
        "displayName": user.display_name if user else "",
        "emails": [user.email] if user and user.email and user.email_verified else [],
    }
