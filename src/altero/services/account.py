"""Changes a person makes to their own account.

Everything that alters a credential asks the browser to prove itself first.
That is not ceremony: a session cookie is what an attacker who borrowed an
unlocked laptop or landed a cross-site request already has, and without
re-authentication each of these is a one-request account takeover. Nothing here
is reachable with an API key, which is a sync credential and not a person.

What counts as proof is :mod:`altero.services.reauth`, not a password field
here. An account can have no password at all -- one made by ``altero user add``
has none until somebody sets one -- and asking such an account for one would
leave it unable to change anything about itself.

Enrolling a second factor is two steps on purpose. A secret is stored
unconfirmed and does not affect sign-in until a code proves the authenticator
actually works; turning the requirement on first is how somebody locks
themselves out of their own library with a mistyped setup.
"""

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from altero.errors import ForbiddenError, InvalidInputError, NotFoundError
from altero.models import (
    ApiKey,
    EmailVerification,
    ProfileVisibility,
    TotpCredential,
    User,
    WebSession,
)
from altero.services import (
    admin,
    emailverify,
    locales,
    logincodes,
    passwords,
    reauth,
    streaming,
    totp,
    webauth,
    websessions,
)
from altero.services.registrationpolicy import RegistrationPolicy
from altero.services.webauth import Notifier

#: Issuer shown in an authenticator app.
TOTP_ISSUER = "altero"


@dataclass(frozen=True, slots=True)
class TotpEnrolment:
    """What the interface needs to show a QR code and take a code back."""

    secret: str
    uri: str


async def require_proof(
    session: AsyncSession,
    user: User,
    record: WebSession | None,
    *,
    password: str | None = None,
    sso_only: bool = False,
) -> None:
    """Raise unless this browser has proved, or proves now, that it is theirs.

    Public because it is not only credentials that want it: restoring a library
    over an existing one is as irreversible as changing a password, and the
    transfer endpoints ask for the same proof. One implementation, so "prove it
    is you" means the same thing wherever it is demanded.

    A thin pass-through to :func:`altero.services.reauth.require`, kept here
    because this is where every caller already looks for it.
    """
    await reauth.require(session, user, record, password=password, sso_only=sso_only)


async def stamp_proof(
    session: AsyncSession, record: WebSession | None, *, sso: bool = False
) -> None:
    """Record that this browser has just proved itself some other way.

    For the paths that establish a proof without a password: a trip through an
    identity provider with ``prompt=login``, and later a passkey assertion.
    Kept here beside :func:`require_proof` so both halves of the seam are in
    one place.
    """
    await reauth.stamp(session, record, sso=sso)


async def set_display_name(session: AsyncSession, user: User, display_name: str) -> User:
    """Change the name shown in the interface.

    No password: this is not a credential, and it is the one thing on the
    settings page that should not feel like a security operation.
    """
    user.display_name = webauth.validate_display_name(display_name)
    await session.commit()
    return user


async def set_profile_visibility(
    session: AsyncSession, user: User, visibility: ProfileVisibility
) -> User:
    """Change who may read the account's profile page.

    No password either, and for a related reason: this hides or shows work its
    owner chose to publish, and nothing about it reaches a credential. Closing
    the page leaves every item flagged, so reopening it publishes exactly what
    was there before.
    """
    user.profile_visibility = visibility
    await session.commit()
    return user


async def set_locale(
    session: AsyncSession,
    user: User,
    *,
    language: str | None,
    time_zone: str | None,
) -> User:
    """Set the interface language and time zone, or clear either to follow the browser.

    No password, for the same reason the display name needs none: neither is a
    credential, and getting the language wrong is a nuisance rather than a
    compromise.
    """
    user.language = locales.normalise_language(language)
    user.time_zone = locales.normalise_time_zone(time_zone)
    await session.commit()
    return user


async def change_password(
    session: AsyncSession,
    user: User,
    *,
    current_password: str | None,
    new_password: str,
    keep: WebSession | None = None,
    record: WebSession | None = None,
    notify: Notifier | None = None,
    password_policy: passwords.PasswordPolicy | None = None,
    revoke_credentials: bool = False,
) -> None:
    """Replace the password, keeping only the session that did it.

    ``revoke_credentials`` removes the ways in that do not use the password
    as well; see :func:`webauth.set_password`.
    """
    await require_proof(session, user, record, password=current_password)
    if new_password == current_password:
        raise InvalidInputError("The new password is the same as the old one")
    await webauth.set_password(
        session,
        user,
        new_password,
        keep=keep,
        notify=notify,
        policy=password_policy,
        revoke_credentials=revoke_credentials,
    )


async def request_email_change(
    session: AsyncSession,
    user: User,
    *,
    new_email: str,
    current_password: str | None = None,
    record: WebSession | None = None,
    registration_policy: RegistrationPolicy | None = None,
    notify: Notifier | None = None,
) -> str:
    """Begin moving the account to ``new_email`` and return the token.

    The address does not change here. It changes when the link is followed,
    which is what stops a typo -- or somebody else's address typed by an
    attacker -- from becoming the account's contact address and taking the
    security notices with it.

    The confirmed address hears of it now, while the move can still be
    stopped: the link proves only the new mailbox, and whoever asked for it
    proved no more than the password or a recently used browser.
    """
    await require_proof(session, user, record, password=current_password)
    address = (
        registration_policy.address(new_email)
        if registration_policy
        else emailverify.normalise(new_email)
    )

    if address == (user.email or ""):
        raise InvalidInputError("That is already your address")

    taken = await session.scalar(select(User).where(User.email == address))
    if taken is not None and taken.id != user.id:
        raise InvalidInputError("That email address is already registered")

    await emailverify.reserve_mail(session, user=user, email=address)
    token = await emailverify.issue(session, user, address)
    await webauth.notify_security(
        user,
        notify,
        subject="A change of address was requested for your altero account",
        body=(
            f"Somebody asked to move the altero account '{user.username}' to "
            f"{address}. Nothing changes unless the link sent there is "
            "followed.\n\nIf this was not you, change your password "
            "immediately: that cancels the change and signs out every other "
            "browser.\n"
        ),
    )
    return token


async def confirm_email(
    session: AsyncSession,
    token: str,
    *,
    registration_policy: RegistrationPolicy | None = None,
    notify: Notifier | None = None,
) -> User:
    """Adopt the address a confirmation link was sent to, telling the old one.

    Other sessions are left alone. The address is not what any of them signed
    in with, and ending them would sign out the owner -- the one person who
    can act on the notice -- while whoever made the change signs straight back
    in with the password they already had.
    """
    pending = await session.scalar(
        select(EmailVerification).where(
            EmailVerification.token_hash == emailverify.hash_token(token)
        )
    )
    owner = await session.get(User, pending.user_id) if pending is not None else None
    previous = owner.email if owner is not None and emailverify.is_verified(owner) else None

    user = await emailverify.confirm(session, token, registration_policy=registration_policy)
    if previous is not None and previous != user.email:
        await webauth.notify_security(
            user,
            notify,
            previous=previous,
            subject="The address on your altero account was changed",
            body=(
                f"The altero account '{user.username}' now uses {user.email}. "
                "Security notices and password resets go there, not here.\n\n"
                "If this was not you, change your password immediately and "
                "change the address back in your account settings. If you can "
                "no longer sign in, ask whoever runs this server for help.\n"
            ),
        )
    return user


async def begin_totp_enrolment(session: AsyncSession, user: User) -> TotpEnrolment:
    """Generate a secret and store it unconfirmed.

    Unconfirmed means sign-in ignores it, and starting it twice simply replaces
    the secret that was never proved. Confirming it does change sign-in, which
    is why the route asks for proof of the account first.
    """
    secret = totp.generate_secret()
    insert = sqlite_insert if session.get_bind().dialect.name == "sqlite" else pg_insert
    statement = insert(TotpCredential).values(user_id=user.id, secret=secret, confirmed=False)
    # A second setup may replace a pending secret only while it is still pending.
    enrolled = await session.scalar(
        statement.on_conflict_do_update(
            index_elements=[TotpCredential.user_id],
            set_={"secret": secret, "last_step": 0, "created": func.now()},
            where=TotpCredential.confirmed.is_(False),
        )
        .returning(TotpCredential)
        .execution_options(populate_existing=True)
    )
    if enrolled is None:
        raise InvalidInputError("An authenticator is already enrolled")
    await session.commit()

    return TotpEnrolment(
        secret=secret,
        uri=totp.provisioning_uri(secret, account=user.username, issuer=TOTP_ISSUER),
    )


async def confirm_totp_enrolment(
    session: AsyncSession, user: User, code: str, *, notify: Notifier | None = None
) -> None:
    """Turn the enrolled authenticator on, once a code proves it works."""
    credential = await session.get(TotpCredential, user.id)
    if credential is None:
        raise InvalidInputError("There is no enrolment to confirm")
    if credential.confirmed:
        raise InvalidInputError("An authenticator is already enrolled")

    step = totp.verify(credential.secret, code)
    if step is None:
        raise ForbiddenError("That code is not valid")

    confirmed = await session.scalar(
        update(TotpCredential)
        .where(
            TotpCredential.user_id == user.id,
            TotpCredential.secret == credential.secret,
            TotpCredential.confirmed.is_(False),
        )
        .values(confirmed=True, last_step=step)
        .returning(TotpCredential.user_id)
    )
    if confirmed is None:
        raise ForbiddenError("That authenticator setup is no longer pending")
    await session.commit()

    await webauth.notify_security(
        user,
        notify,
        subject="An authenticator app was added to your altero account",
        body=(
            "Signing in to this altero account now asks for a code from an "
            "authenticator app.\n\nIf this was not you, change your password "
            "immediately.\n"
        ),
    )


async def disable_totp(
    session: AsyncSession,
    user: User,
    *,
    current_password: str | None = None,
    record: WebSession | None = None,
    notify: Notifier | None = None,
) -> None:
    """Remove the second factor. Needs proof, since it weakens the account."""
    await require_proof(session, user, record, password=current_password)

    credential = await session.get(TotpCredential, user.id)
    if credential is None:
        raise InvalidInputError("No authenticator is enrolled")

    await session.delete(credential)
    await session.commit()

    await webauth.notify_security(
        user,
        notify,
        subject="The authenticator app on your altero account was removed",
        body=(
            "Signing in to this altero account no longer asks for a code.\n\n"
            "If this was not you, change your password immediately.\n"
        ),
    )


async def remove_factors(session: AsyncSession, user: User) -> bool:
    """Take every second factor off ``user``, for the operator; say if there was one.

    A sign-in still waiting for a factor ends with it, as whoever began that
    one knew the password and was asked for more.
    """
    removed = await logincodes.is_enrolled(session, user)
    await logincodes.disable(session, user)
    credential = await session.get(TotpCredential, user.id)
    if credential is not None:
        removed = removed or credential.confirmed
        await session.delete(credential)
    await session.commit()
    await websessions.revoke_all(session, user)
    return removed


async def is_totp_active(session: AsyncSession, user: User) -> bool:
    """Return whether a *confirmed* authenticator is enrolled."""
    credential = await session.get(TotpCredential, user.id)
    return credential is not None and credential.confirmed


async def enable_email_factor(
    session: AsyncSession,
    user: User,
    *,
    current_password: str | None = None,
    record: WebSession | None = None,
    notify: Notifier | None = None,
) -> None:
    """Take the second factor as a code sent to the account's address.

    Refused without a *confirmed* address, and that is the whole of the
    enrolment check. A factor sent to an address nobody has proved they hold
    would be a second factor in name only -- and worse than none, because the
    account would believe itself protected while the codes went to whoever
    typed the address in.
    """
    await require_proof(session, user, record, password=current_password)

    if not emailverify.is_verified(user):
        raise InvalidInputError(
            "Confirm your email address first, so the codes go somewhere you "
            "have proved you can read"
        )
    if await logincodes.is_enrolled(session, user):
        raise InvalidInputError("Codes by email are already turned on")

    await logincodes.enrol(session, user)

    await webauth.notify_security(
        user,
        notify,
        subject="Sign-in codes by email were turned on for your altero account",
        body=(
            "Signing in to this altero account now asks for a code sent to this "
            "address.\n\nIf this was not you, change your password "
            "immediately.\n"
        ),
    )


async def disable_email_factor(
    session: AsyncSession,
    user: User,
    *,
    current_password: str | None = None,
    record: WebSession | None = None,
    notify: Notifier | None = None,
) -> None:
    """Stop asking for a code by email. Needs proof: it weakens the account."""
    await require_proof(session, user, record, password=current_password)

    if not await logincodes.is_enrolled(session, user):
        raise InvalidInputError("Codes by email are not turned on")

    await logincodes.disable(session, user)

    await webauth.notify_security(
        user,
        notify,
        subject="Sign-in codes by email were turned off for your altero account",
        body=(
            "Signing in to this altero account no longer asks for a code sent "
            "to this address.\n\nIf this was not you, change your password "
            "immediately.\n"
        ),
    )


async def list_sessions(session: AsyncSession, user: User) -> list[WebSession]:
    """Return this account's live browser sessions, most recent first."""
    result = await session.scalars(
        select(WebSession)
        .where(
            WebSession.user_id == user.id,
            WebSession.expires >= datetime.now(UTC).replace(tzinfo=None),
        )
        .order_by(WebSession.last_seen.desc())
    )
    return list(result)


async def revoke_session(
    session: AsyncSession, user: User, session_id: int, *, current: WebSession
) -> None:
    """End one of this account's sessions.

    Signing out the session making the request is allowed -- it is the same as
    signing out -- but it is the caller's job to clear the cookie afterwards.
    """
    record = await session.get(WebSession, session_id)
    if record is None or record.user_id != user.id:
        raise ForbiddenError("That session is not yours")
    await websessions.revoke(session, record)


async def revoke_other_sessions(session: AsyncSession, user: User, *, keep: WebSession) -> None:
    """Sign out everywhere except here."""
    await websessions.revoke_all(session, user, keep=keep)


# --------------------------------------------------------------------------
# API keys
#
# Creating one asks for the password; revoking one does not. Creating hands out
# a new credential, and belongs with every other credential change here.
# Revoking only takes access away, and the moment somebody reaches for it is
# the moment a key has leaked -- making them find their password first is
# friction in precisely the wrong place.
# --------------------------------------------------------------------------

#: Longest name accepted for a key.
MAX_KEY_NAME = 255


async def list_keys(session: AsyncSession, user: User) -> list[ApiKey]:
    """Return this account's API keys, newest first.

    Keys with no recorded date sort last: they predate the column and there is
    nothing to order them by.
    """
    result = await session.scalars(
        select(ApiKey)
        .where(ApiKey.user_id == user.id)
        .order_by(ApiKey.created.desc().nullslast(), ApiKey.id.desc())
    )
    return list(result)


async def create_key(
    session: AsyncSession,
    user: User,
    *,
    name: str,
    current_password: str | None = None,
    record: WebSession | None = None,
    write: bool = True,
    groups: bool = True,
    sso_only: bool = False,
    notify: Notifier | None = None,
) -> ApiKey:
    """Issue a key for this account and return it, once.

    The value is readable on the object that comes back and is not offered
    again afterwards, which is the same promise `altero key add` makes.

    Full access by default, because the overwhelmingly common reason to make
    one here is to sync a Zotero client, and a key that cannot write or cannot
    see groups presents to that client as a server which has lost things.
    """
    await require_proof(session, user, record, password=current_password, sso_only=sso_only)

    label = name.strip()
    if not label:
        # A list of unnamed keys is a list nobody can act on; if you cannot
        # tell which is which you cannot safely revoke any of them.
        raise InvalidInputError("A key needs a name, so you can tell it apart later")
    if len(label) > MAX_KEY_NAME:
        raise InvalidInputError("That name is too long")

    created = await admin.create_api_key(
        session,
        username=user.username,
        name=label,
        read=True,
        write=write,
        notes=True,
        files=True,
        all_groups_read=groups,
        all_groups_write=groups and write,
    )
    # A key outlives the browser that made it and a change of password, so
    # the owner hears of it as of any other lasting way in.
    await webauth.notify_security(
        user,
        notify,
        subject="An API key was created for your altero account",
        body=(
            f"An API key named '{label}' was created for the altero account "
            f"'{user.username}'. It keeps working until it is revoked, also after "
            "a password change.\n\n"
            "If this was not you, revoke it under Settings, API keys, and change "
            "your password.\n"
        ),
    )
    return created


async def revoke_key(session: AsyncSession, user: User, key_id: int) -> None:
    """Delete one of this account's keys, so it stops working immediately."""
    record = await session.get(ApiKey, key_id)
    if record is None:
        raise NotFoundError("No such key")
    if record.user_id != user.id:
        raise ForbiddenError("That key is not yours")

    await session.delete(record)
    # Streaming connections drop what this key reached.
    streaming.note_access_change(session.sync_session, user.id)
    await session.commit()
