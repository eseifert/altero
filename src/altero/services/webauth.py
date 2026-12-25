"""Registration, sign-in and second factors for the web interface.

Kept apart from :mod:`altero.services.auth`, which answers what an API key may
do. This module answers who a person is. The two meet only in the routes, and
the v3 API's key-based path is untouched by anything here -- a sync client's
credential must go on working exactly as it did, since that compatibility is
the reason this project exists.

Registration is closed by default and opens for three cases: the deployment
said so (``ALTERO_OPEN_REGISTRATION``), the instance has no users at all, or
the address being registered has an invitation waiting. The second is what
makes a fresh container reachable by its owner without shell access; the third
is what makes inviting somebody who is not here yet work at all.
"""

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from altero.errors import ForbiddenError, InvalidInputError
from altero.models import (
    ApiKey,
    FederatedIdentity,
    PasskeyCredential,
    PasswordReset,
    TotpCredential,
    User,
    WebSession,
)
from altero.models.oauth import OAuthGrant
from altero.services import (
    admin,
    emailverify,
    invitations,
    logincodes,
    loginlimits,
    passwords,
    registrationlimits,
    streaming,
    totp,
    websessions,
)
from altero.services.mail import Message

logger = logging.getLogger("altero.webauth")

#: Something that attempts to deliver a message. Injected rather than built
#: here so that this module stays free of configuration and of I/O in tests.
Notifier = Callable[[Message], Awaitable[bool]]

#: What a failed sign-in says, whatever the reason. A message that told a wrong
#: password from an unknown account would turn the form into a list of who has
#: one.
BAD_CREDENTIALS = "That username and password do not match"


@dataclass(frozen=True, slots=True)
class LoginResult:
    """The outcome of a successful first factor."""

    token: str
    session: WebSession
    #: The factor still to come, or ``None`` when the session is complete.
    needs_factor: str | None


#: Longest username and display name, which is what their columns hold.
MAX_NAME_LENGTH = 255


def validate_username(username: str) -> str:
    """Return ``username`` trimmed, or raise if it cannot be one.

    The bar on "@" is what keeps sign-in unambiguous. A single field accepts
    either a username or an address, and the shape of what was typed picks the
    column; a username containing "@" could therefore name somebody else's
    address, and one of the two accounts would stop being reachable by the
    identifier its owner expects.
    """
    candidate = username.strip()
    if not candidate:
        raise InvalidInputError("A username is required")
    if len(candidate) > MAX_NAME_LENGTH:
        raise InvalidInputError("That username is too long")
    if len(candidate.splitlines()) > 1 or "\t" in candidate:
        raise InvalidInputError("A username must be on one line")
    if "@" in candidate:
        raise InvalidInputError(
            "A username may not contain '@', because sign-in accepts either a "
            "username or an email address"
        )
    return candidate


def validate_display_name(display_name: str) -> str:
    """Return ``display_name`` on one line, or raise if it is too long.

    It is written into mail sent to other people, where several lines of it
    would pass for the message.
    """
    name = " ".join(display_name.split())
    if len(name) > MAX_NAME_LENGTH:
        raise InvalidInputError("That display name is too long")
    return name


async def no_accounts_yet(session: AsyncSession) -> bool:
    """Return whether this instance has no users at all."""
    return (await session.scalar(select(func.count()).select_from(User))) == 0


async def registration_open(
    session: AsyncSession,
    *,
    allow: bool = False,
    email: str | None = None,
    invitation_token: str | None = None,
    mailbox_checked: bool = False,
) -> bool:
    """Return whether an account may be registered right now.

    Three ways in, in the order they are checked:

    - ``allow``, the deployment's own setting.
    - The very first account, always, because otherwise a fresh instance can
      only be set up from a shell.
    - An unanswered invitation to ``email``. Inviting an address that has no
      account here is the documented way to bring somebody into a group, and
      without this the link they receive lands on a registration form that
      refuses them -- which made the whole path unreachable on any instance
      that had not opened registration outright.

      Knowing the address is not enough, or anybody who knew who had been
      invited could take the address first and leave the invitee refused. The
      invitation's token, sent only to that mailbox, has to come with it --
      unless ``mailbox_checked`` says the address will be proved anyway, as
      an application for approval does before anything else happens.
    """
    if allow:
        return True
    if await no_accounts_yet(session):
        return True
    if email and (invitation_token or mailbox_checked):
        return await invitations.pending_for_email(session, email, token=invitation_token)
    return False


async def register(
    session: AsyncSession,
    *,
    username: str,
    password: str,
    email: str,
    display_name: str = "",
    allow_registration: bool = False,
    password_policy: passwords.PasswordPolicy | None = None,
    approval_required: bool = False,
    invitation_token: str | None = None,
) -> User:
    """Create an account and its personal library, with a password and address.

    The address is required and starts unverified. Confirming it is a separate
    step, and one that gates only whether security mail is sent -- see
    :mod:`altero.services.emailverify`.
    """
    username = validate_username(username)
    display_name = validate_display_name(display_name)

    # Everything is validated before the user is created, so a refused
    # password or a mistyped address does not leave a half-made account behind.
    address = emailverify.normalise(email)
    passwords.validate_password(password, policy=password_policy)
    if approval_required:
        await registrationlimits.lock_capacity(session)
        if not await no_accounts_yet(session):
            await session.rollback()
            raise ForbiddenError("Use verified registration with administrator approval")

    # Checked with the address in hand, because an invitation to it is one of
    # the three things that opens the door.
    if not await registration_open(
        session, allow=allow_registration, email=address, invitation_token=invitation_token
    ):
        raise ForbiddenError("Registration is closed on this server")

    taken = await session.scalar(select(User).where(func.lower(User.email) == address))
    if taken is not None:
        raise InvalidInputError("That email address is already registered")

    user = await admin.create_user(
        session, username=username, display_name=display_name or username, email=address
    )
    await set_password(session, user, password, policy=password_policy)
    return user


async def set_password(
    session: AsyncSession,
    user: User,
    password: str,
    *,
    keep: WebSession | None = None,
    notify: Notifier | None = None,
    policy: passwords.PasswordPolicy | None = None,
    revoke_credentials: bool = False,
) -> None:
    """Set ``user``'s password and end their other sessions.

    A password is replaced because it might be known to someone else. Leaving
    the sessions it opened alive would make the change cosmetic, so they go --
    all but ``keep``, which is the browser doing the changing.

    The ways in that do not use the password -- API keys, passkeys, connected
    directory accounts and approved applications -- stay unless
    ``revoke_credentials`` says otherwise. A change is often routine, and
    taking them unasked would stop every synced Zotero client without a word;
    somebody who suspects the account was taken over asks for them to go.

    The owner is told, if there is a confirmed address to tell. That notice is
    the thing that turns a silent takeover into a noticed one, which is why it
    is sent here rather than left to the caller to remember. It says which of
    the two happened, since what still works is what an intruder kept.
    """
    passwords.validate_password(password, policy=policy)
    user.password_hash = await passwords.hash_password_async(password)
    user.password_changed = datetime.now(UTC).replace(tzinfo=None)
    # A link still unused would set another over this one, for whoever holds it.
    await session.execute(delete(PasswordReset).where(PasswordReset.user_id == user.id))
    await session.commit()
    await websessions.revoke_all(session, user, keep=keep)
    # What the notice of a requested change of address tells the owner to do.
    await emailverify.cancel_change(session, user)
    if revoke_credentials:
        await _revoke_ways_in(session, user)

    others = (
        "Its API keys, passkeys, connected accounts and connected applications were removed."
        if revoke_credentials
        else "Its API keys, passkeys, connected accounts and connected applications keep "
        "working; review them under Settings."
    )
    await notify_security(
        user,
        notify,
        subject="Your altero password was changed",
        body=(
            f"The password on the altero account '{user.username}' was just changed, "
            f"and every other signed-in browser was signed out. {others}\n\n"
            "If this was you, there is nothing to do.\n\n"
            "If it was not, whoever changed it can now sign in as you. Ask "
            "whoever runs this server to reset the password from the command "
            "line with `altero user password`."
        ),
    )


async def _revoke_ways_in(session: AsyncSession, user: User) -> None:
    """Remove every credential of ``user``'s that works without the password.

    The browser sessions are :func:`websessions.revoke_all`'s. An application's
    tokens go with its grant, by the cascade on the foreign key.
    """
    for model in (ApiKey, PasskeyCredential, FederatedIdentity, OAuthGrant):
        for row in await session.scalars(select(model).where(model.user_id == user.id)):
            await session.delete(row)
    # A key's streaming connection stops hearing of its libraries.
    streaming.note_access_change(session.sync_session, user.id)
    await session.commit()


async def notify_security(
    user: User,
    notify: Notifier | None,
    *,
    subject: str,
    body: str,
    previous: str | None = None,
) -> bool:
    """Tell ``user`` about a change to their account, if that is possible.

    Silent for an account with no address, and for one whose address has not
    been confirmed: nobody has proved they hold it, so a notice sent there may
    be going to whoever typed it rather than to the owner.

    ``previous`` is a confirmed address the account has just given up, sent
    to instead: the change of address itself is the one notice the new
    address must not be the only one to hear about.

    Never raises. What this reports has already happened, and a relay that is
    down is not a reason to fail the request that changed it -- that would
    discard the change and keep the problem.
    """
    if notify is None or (previous is None and not emailverify.is_verified(user)):
        return False

    address = previous or user.email
    assert address is not None
    try:
        return await notify(Message(to=address, subject=subject, body=body))
    except Exception:
        logger.exception("Could not send a security notification to %s", address)
        return False


async def login(
    session: AsyncSession,
    *,
    username: str,
    password: str,
    user_agent: str = "",
    address: str = "unknown",
) -> LoginResult:
    """Check a username and password and open a session.

    The session that comes back may still be pending a second factor; see
    :attr:`LoginResult.needs_factor`. It exists either way, so that the factor
    can be presented against something rather than against a re-sent password.
    """
    # One field, two columns, and the shape of what was typed decides which.
    # Searching both at once would make a username equal to somebody else's
    # address match two rows, with an arbitrary winner; usernames may not
    # contain "@" (see validate_username), so this is unambiguous.
    identifier = username.strip().lower()
    if "@" in identifier:
        user = await session.scalar(select(User).where(func.lower(User.email) == identifier))
    else:
        user = await admin.find_by_username(session, username)

    # The budget a refusal shows is what was typed, known or not. The account's
    # own, which its username and address share, is spent out of sight: see
    # loginlimits.reserve for why, and below for how it still refuses.
    admission = await loginlimits.reserve(
        session,
        account=f"name:{identifier}",
        hidden=f"user:{user.id}" if user else None,
        address=address,
        stage="password",
    )

    # Verified even when there is no such user, against a dummy hash, so that
    # an unknown name does not answer faster than a known one -- and even when
    # the account's budget is spent, so that it does not answer faster either.
    verified = await passwords.verify_password_async(user.password_hash if user else None, password)
    if not verified or admission.blocked:
        raise ForbiddenError(BAD_CREDENTIALS)
    assert user is not None  # implied by the check above; narrows the type

    # Checked after the password, deliberately. Refusing a suspended account
    # before it proves who it is would turn this form into a way of asking
    # which accounts have been suspended.
    if user.disabled_at is not None:
        raise ForbiddenError(
            "This account has been suspended. Ask whoever runs this server about it."
        )

    # The plain password is in hand exactly here, so this is the only moment a
    # hash made at older parameters can be brought up to the current ones.
    checked = kept = user.password_hash
    assert checked is not None  # implied by the check above, as well
    if passwords.needs_rehash(checked):
        kept = await passwords.hash_password_async(password)

    # Only if it is still the password. One changed while this one was being
    # checked ended every session there was, and the one opened below would
    # have come after that. Written rather than read, so that a change waits
    # for the session to be there and then ends it with the others.
    unchanged = await session.scalar(
        update(User)
        .where(User.id == user.id, User.password_hash == checked)
        .values(password_hash=kept)
        .returning(User.id)
    )
    if unchanged is None:
        await session.rollback()
        raise ForbiddenError(BAD_CREDENTIALS)

    pending = await _outstanding_factor(session, user)
    token, record = await websessions.create(
        session, user, pending_factor=pending, user_agent=user_agent
    )
    await loginlimits.succeed(session, admission)
    return LoginResult(token=token, session=record, needs_factor=pending)


async def _outstanding_factor(session: AsyncSession, user: User) -> str | None:
    """Return the second factor ``user`` must still present, if any.

    Only a *confirmed* enrolment counts. A secret stored while somebody was
    part-way through setting up an authenticator must not start being demanded,
    or an interrupted setup is an account nobody can sign in to.

    An authenticator wins where both are enrolled, without asking: it is the
    stronger of the two, and an account that has one wanting the weaker can say
    so on the screen -- see :func:`alternative_factors`. Choosing the weaker by
    default because it is more convenient is how a second factor stops being
    one.
    """
    enrolled = await session.get(TotpCredential, user.id)
    if enrolled is not None and enrolled.confirmed:
        return "totp"
    if await logincodes.is_enrolled(session, user):
        return "email"
    return None


async def alternative_factors(session: AsyncSession, user: User, current: str | None) -> list[str]:
    """Return the other factors this account could present instead.

    What the "use a code by email instead" button on the second-factor screen
    is drawn from, and the answer to a lost phone: without it, an account with
    an authenticator it can no longer reach has one way back in, which is to
    find whoever runs the server.

    Told only to a session that has already proved the password, so it
    discloses nothing to a stranger.
    """
    available: list[str] = []
    if current != "email" and await logincodes.is_enrolled(session, user):
        available.append("email")
    return available


async def switch_factor(session: AsyncSession, record: WebSession, factor: str) -> None:
    """Point a pending sign-in at a different factor of the same account.

    Refused unless the account really has it, and unless a factor is genuinely
    outstanding -- otherwise this would be a way of putting an already complete
    session back into a state where a code could be presented against it.
    """
    if record.pending_factor is None:
        raise ForbiddenError("This session is not waiting for a factor")

    user = await session.get(User, record.user_id)
    if user is None:  # pragma: no cover - defensive
        raise ForbiddenError("This session is not waiting for a factor")

    if factor not in await alternative_factors(session, user, record.pending_factor):
        raise ForbiddenError("That is not a way of signing in to this account")

    record.pending_factor = factor
    await session.commit()


async def complete_email_code(
    session: AsyncSession, record: WebSession, code: str, *, address: str = "unknown"
) -> None:
    """Clear an outstanding emailed code on ``record``."""
    if record.pending_factor != "email":
        raise ForbiddenError("This session is not waiting for a code")

    admission = await loginlimits.reserve(
        session, account=f"user:{record.user_id}", address=address, stage="factor"
    )
    await logincodes.verify(session, record, code)
    record.pending_factor = None
    await session.commit()
    await loginlimits.succeed(session, admission)


async def enrol_totp(
    session: AsyncSession,
    user: User,
    *,
    confirm_with: str | None,
) -> str:
    """Enrol an authenticator app and return the secret to display.

    ``confirm_with`` is a code produced from the secret being enrolled. Passing
    one is how a caller proves the app is working before the factor starts
    being required; enrolling without that check is how someone locks
    themselves out of their own library. ``None`` skips the proof and is meant
    for tests and for the command line.
    """
    secret = totp.generate_secret()

    if confirm_with is not None and totp.verify(secret, confirm_with) is None:
        raise ForbiddenError("That code does not match the secret being enrolled")

    existing = await session.get(TotpCredential, user.id)
    if existing is not None:
        await session.delete(existing)
        await session.flush()

    # Confirmed outright: this path is the command line and the tests, where
    # there is no second step to come. The interface uses
    # altero.services.account, which stores it unconfirmed first.
    session.add(TotpCredential(user_id=user.id, secret=secret, confirmed=True))
    await session.commit()
    return secret


async def complete_totp(
    session: AsyncSession, record: WebSession, code: str, *, address: str = "unknown"
) -> None:
    """Clear the outstanding TOTP factor on ``record``.

    Refuses a code at or below the last accepted step. A code is valid for its
    whole step and the window either side, so without that check whoever else
    saw it -- over a shoulder, in a log -- gets a second login out of it.
    """
    if record.pending_factor != "totp":
        raise ForbiddenError("This session is not waiting for a code")

    admission = await loginlimits.reserve(
        session, account=f"user:{record.user_id}", address=address, stage="factor"
    )
    enrolled = await session.get(TotpCredential, record.user_id)
    if enrolled is None:  # pragma: no cover - defensive
        raise ForbiddenError("No authenticator is enrolled")

    step = totp.verify(enrolled.secret, code)
    if step is None or step <= enrolled.last_step:
        raise ForbiddenError("That code is not valid")

    claimed = await session.scalar(
        update(TotpCredential)
        .where(
            TotpCredential.user_id == record.user_id,
            TotpCredential.secret == enrolled.secret,
            TotpCredential.confirmed.is_(True),
            TotpCredential.last_step < step,
        )
        .values(last_step=step)
        .returning(TotpCredential.user_id)
    )
    if claimed is None:
        raise ForbiddenError("That code is not valid")
    record.pending_factor = None
    await session.commit()
    await loginlimits.succeed(session, admission)
