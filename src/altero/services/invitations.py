"""Offering somebody membership of a group library.

Addressed to an email address rather than to an account, because the usual
reason to invite someone is that they are not here yet. When the address does
match an account the invitation is linked to it and raised as a notification,
so it can be answered in the interface; when it does not, the emailed token is
the credential and whoever later registers with that address can accept.

An invitation may instead name an account, by username or id, for an inviter
who has no address to send to. It is addressed to that account alone, answered
in its notifications, and nobody else learns from it whether the account
exists -- see :func:`invite_account`.

Only an admin of the library may invite. Membership and the ability to hand
membership out are different things, and a group where every member can add
anyone is a group nobody can keep track of.
"""

import hashlib
import secrets
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from sqlalchemy import ColumnElement, and_, exists, or_, select, true, update
from sqlalchemy.ext.asyncio import AsyncSession

from altero.errors import (
    ForbiddenError,
    InvalidInputError,
    NotFoundError,
    RegistrationLimitError,
)
from altero.models import GroupMember, Invitation, Library, LibraryType, MemberPermission, User
from altero.services import admin, emailverify, groups, notifications, registrationlimits, writes
from altero.services.groups import MEMBER_PERMISSIONS

PENDING = "pending"
ACCEPTED = "accepted"
DECLINED = "declined"
REVOKED = "revoked"

#: How long an invitation stays answerable.
LIFETIME_DAYS = 14

TOKEN_BYTES = 32

#: Roles an invitation may offer.
ROLES = ("member", "admin")


def described(role: str, permission: str) -> str:
    """Say what is being offered, for the notification that offers it.

    A membership is two answers now, and somebody invited to read a library
    should be told that before they accept rather than after they try to add
    something.
    """
    if role == "admin":
        return "an administrator"
    return {
        MemberPermission.READ.value: "a member who can read it",
        MemberPermission.ADD.value: "a member who can add to it but not remove from it",
        MemberPermission.OWN.value: "a member who can work on their own items in it",
    }.get(permission, "a member")


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def require_admin(session: AsyncSession, library: Library, user: User) -> None:
    """Raise unless ``user`` administers ``library``.

    Delegated, so that "who may hand membership out" has one definition however
    it is reached -- the API's group endpoints ask the same question.
    """
    await groups.require_admin(session, library, user.id)


def _backed() -> ColumnElement[bool]:
    """Whether whoever sent an invitation could still send it.

    Membership is handed out on the inviter's authority, so it lasts no longer
    than that does. Losing the role revokes what they sent (see
    ``groups._revoke_unbacked``); this also holds while they are suspended, and
    for what was sent before either was checked.
    """
    return exists().where(
        GroupMember.library_id == Invitation.library_id,
        GroupMember.user_id == Invitation.invited_by,
        GroupMember.role == "admin",
        User.id == Invitation.invited_by,
        User.disabled_at.is_(None),
    )


async def pending_for_email(session: AsyncSession, email: str, *, token: str | None = None) -> bool:
    """Return whether ``email`` has an invitation still waiting to be answered.

    Asked during registration: an address somebody invited is allowed to make
    an account even where registration is otherwise closed, which is what makes
    inviting a person who is not here yet work.

    Args:
        token: When given, the invitation must be the one it names -- the proof
            that whoever asks received the mail, rather than knowing the address.
    """
    address = emailverify.normalise(email)
    conditions = [
        Invitation.email == address,
        Invitation.status == PENDING,
        Invitation.expires >= _now(),
        _backed(),
    ]
    if token is not None:
        conditions.append(Invitation.token_hash == hash_token(token))
    found = await session.scalar(select(Invitation).where(*conditions))
    return found is not None


#: Invitations one account may send in an hour.
INVITER_BUDGET = registrationlimits.Budget("invitation-sender", "", 30, timedelta(hours=1))

#: Invitations one address may receive in a day, from everybody together.
ADDRESS_BUDGET = registrationlimits.Budget("invitation-address", "", 5, timedelta(days=1))

#: Invitations in a day that may name one account the same way, by username or
#: by id. Counted by what was typed, so that running out says nothing about
#: which username goes with which id.
NAMED_BUDGET = registrationlimits.Budget("invitation-named", "", 5, timedelta(days=1))

#: Invitations one account may receive in a day when named rather than mailed,
#: however it was named. Past it nothing is sent, and the inviter is not told.
ACCOUNT_BUDGET = registrationlimits.Budget("invitation-account", "", 5, timedelta(days=1))


async def _reserve(
    session: AsyncSession, inviter: User, recipient: registrationlimits.Budget
) -> None:
    try:
        await registrationlimits.reserve(
            session, replace(INVITER_BUDGET, value=str(inviter.id)), recipient
        )
    except RegistrationLimitError as error:
        raise RegistrationLimitError(
            error.retry_after, "Too many invitations. Try again later."
        ) from error


async def reserve_mail(session: AsyncSession, *, inviter: User, email: str) -> None:
    """Spend one invitation from the inviter's budget and the address's.

    Raises:
        RegistrationLimitError: If either is spent, with when to try again.
    """
    await _reserve(session, inviter, replace(ADDRESS_BUDGET, value=emailverify.normalise(email)))


def _check_offer(library: Library, role: str, permission: str) -> None:
    """Raise unless ``library`` can be offered at ``role`` and ``permission``."""
    if library.type is not LibraryType.GROUP:
        raise InvalidInputError("Only a group library has members")
    if role not in ROLES:
        raise InvalidInputError(f"A role must be one of {', '.join(ROLES)}")
    if permission not in MEMBER_PERMISSIONS:
        raise InvalidInputError(f"A permission must be one of {', '.join(MEMBER_PERMISSIONS)}")
    if role == "admin" and permission != MemberPermission.INHERIT:
        raise InvalidInputError("An administrator of a group cannot be restricted")


async def _require_not_member(session: AsyncSession, library: Library, user: User) -> None:
    existing_member = await session.scalar(
        select(GroupMember).where(
            GroupMember.library_id == library.id, GroupMember.user_id == user.id
        )
    )
    if existing_member is not None:
        raise InvalidInputError("They are already a member of this group")


async def _notify(
    session: AsyncSession, invitation: Invitation, invited: User, inviter: User, library: Library
) -> None:
    await notifications.raise_for(
        session,
        invited,
        kind="invitation",
        subject=f"{inviter.display_name or inviter.username} invited you to “{library.name}”",
        body=(
            f"You have been invited to join the group library “{library.name}” "
            f"as {described(invitation.role, invitation.permission)}."
        ),
        invitation_id=invitation.id,
    )


async def invite_with_token(
    session: AsyncSession,
    *,
    library: Library,
    inviter: User,
    email: str,
    role: str = "member",
    permission: str = MemberPermission.INHERIT.value,
) -> tuple[Invitation, str]:
    """Invite ``email`` and return the invitation with its token.

    The token is returned here and nowhere else. An outstanding invitation for
    the same address is reused rather than duplicated, so sending a reminder
    does not leave two live tokens and two rows to answer.
    """
    _check_offer(library, role, permission)
    await require_admin(session, library, inviter)
    address = emailverify.normalise(email)

    invited = await session.scalar(select(User).where(User.email == address))
    # A registration's address is only a claim until its mailbox is proved.
    # Linking it here would disclose the invitation and let whoever typed the
    # address join the group without ever seeing the mailed token.
    if invited is not None and not emailverify.is_verified(invited):
        invited = None
    if invited is not None:
        await _require_not_member(session, library, invited)

    outstanding = await session.scalar(
        select(Invitation).where(
            Invitation.library_id == library.id,
            Invitation.email == address,
            Invitation.status == PENDING,
        )
    )

    token = secrets.token_urlsafe(TOKEN_BYTES)
    if outstanding is not None:
        # Re-issued rather than reused: the previous token may have gone to an
        # address that was mistyped, or into a mailbox somebody else reads.
        outstanding.token_hash = hash_token(token)
        outstanding.expires = _now() + timedelta(days=LIFETIME_DAYS)
        outstanding.role = role
        outstanding.invited_by = inviter.id
        outstanding.permission = permission
        outstanding.user_id = invited.id if invited else None
        await session.commit()
        return outstanding, token

    invitation = Invitation(
        library_id=library.id,
        email=address,
        user_id=invited.id if invited else None,
        role=role,
        permission=permission,
        invited_by=inviter.id,
        token_hash=hash_token(token),
        status=PENDING,
        expires=_now() + timedelta(days=LIFETIME_DAYS),
    )
    session.add(invitation)
    await session.commit()

    if invited is not None:
        await _notify(session, invitation, invited, inviter, library)

    return invitation, token


async def invite_account(
    session: AsyncSession,
    *,
    library: Library,
    inviter: User,
    user_id: int | None = None,
    username: str | None = None,
    role: str = "member",
    permission: str = MemberPermission.INHERIT.value,
) -> Invitation | None:
    """Invite the account ``user_id`` or ``username`` names, within both budgets.

    For an inviter with no address to send to. The invitation is addressed to
    the account itself and raised in its notifications; it is answered there,
    by signing in, as any invitation is.

    Returns ``None`` when no account that could be invited is named, after
    spending the same budgets, so the inviter cannot tell that apart from an
    invitation sent: the offer is checked before the account is looked up, and
    the budget is spent for a name nobody holds as for one somebody does. Nor
    when the account has been invited often enough today, since hearing so for
    an id would tell which username it belongs to. A username is matched
    without regard to case, as at sign-in.
    """
    _check_offer(library, role, permission)
    await require_admin(session, library, inviter)

    if user_id is not None:
        named = f"id:{user_id}"
    else:
        assert username is not None
        named = f"name:{admin.fold_username(username.strip())}"
    await _reserve(session, inviter, replace(NAMED_BUDGET, value=named))
    if user_id is not None:
        invited = await session.get(User, user_id)
    else:
        invited = await admin.find_by_username(session, username or "")
    if invited is None:
        return None
    await _require_not_member(session, library, invited)
    try:
        await registrationlimits.reserve(session, replace(ACCOUNT_BUDGET, value=str(invited.id)))
    except RegistrationLimitError:
        # The refusal rolled back, and the caller still answers with this row.
        await session.refresh(library)
        return None

    outstanding = await session.scalar(
        select(Invitation).where(
            Invitation.library_id == library.id,
            Invitation.email.is_(None),
            Invitation.user_id == invited.id,
            Invitation.status == PENDING,
        )
    )
    if outstanding is not None:
        outstanding.expires = _now() + timedelta(days=LIFETIME_DAYS)
        outstanding.role = role
        outstanding.invited_by = inviter.id
        outstanding.permission = permission
        await session.commit()
        return outstanding

    # The token is never sent: signing in to the account is the credential.
    invitation = Invitation(
        library_id=library.id,
        email=None,
        user_id=invited.id,
        role=role,
        permission=permission,
        invited_by=inviter.id,
        token_hash=hash_token(secrets.token_urlsafe(TOKEN_BYTES)),
        status=PENDING,
        expires=_now() + timedelta(days=LIFETIME_DAYS),
    )
    session.add(invitation)
    await session.commit()
    await _notify(session, invitation, invited, inviter, library)
    return invitation


async def invite(
    session: AsyncSession,
    *,
    library: Library,
    inviter: User,
    email: str,
    role: str = "member",
    permission: str = MemberPermission.INHERIT.value,
) -> Invitation:
    """Invite ``email``, discarding the token.

    For callers that only deliver in-app; the emailed link needs
    :func:`invite_with_token`.
    """
    invitation, _ = await invite_with_token(
        session, library=library, inviter=inviter, email=email, role=role, permission=permission
    )
    return invitation


async def by_token(session: AsyncSession, token: str) -> Invitation:
    """Return the invitation an emailed link identifies."""
    if not token:
        raise NotFoundError("No such invitation")
    invitation = await session.scalar(
        select(Invitation).where(Invitation.token_hash == hash_token(token))
    )
    if invitation is None:
        raise NotFoundError("No such invitation")
    return invitation


async def pending_for_library(session: AsyncSession, library: Library) -> list[Invitation]:
    """Return the invitations by address the library's administrators may see.

    Not those to an account named by username or id: listing one would tell
    the administrators that the account exists, which the invitation's answer
    took care not to. They lapse unanswered like any other.
    """
    result = await session.scalars(
        select(Invitation).where(
            Invitation.library_id == library.id,
            Invitation.status == PENDING,
            Invitation.email.is_not(None),
        )
    )
    return list(result)


async def pending_for_user(session: AsyncSession, user: User) -> list[Invitation]:
    """Return invitations this person can answer.

    Only a verified, matching address proves who may answer an invitation by
    address without the mailed token. Its stored user_id is not proof: older
    invitations linked accounts before verifying their addresses, and an
    account may since have changed its address. An invitation without an
    address names the account itself.
    """
    addressed = and_(Invitation.email.is_(None), Invitation.user_id == user.id)
    if emailverify.is_verified(user):
        addressed = or_(addressed, Invitation.email == user.email)

    result = await session.scalars(
        select(Invitation)
        .where(Invitation.status == PENDING, Invitation.expires >= _now(), _backed())
        .where(addressed)
        .order_by(Invitation.created.desc())
    )
    return list(result)


def _require_answerable(invitation: Invitation, user: User, *, token: str | None) -> None:
    """Raise unless ``user`` may answer ``invitation`` right now."""
    if invitation.status != PENDING:
        raise ForbiddenError("That invitation has already been answered")
    if invitation.expires < _now():
        raise ForbiddenError("That invitation has expired")
    if invitation.email is None:
        # Addressed to an account: being signed in to it is the whole proof.
        if invitation.user_id != user.id:
            raise ForbiddenError("That invitation was not addressed to you")
        return
    # The invitation names an address. Holding the row, or its id, is not the
    # same as being the person it was offered to.
    if invitation.email != (user.email or ""):
        raise ForbiddenError("That invitation was not addressed to you")
    has_token = token is not None and secrets.compare_digest(
        invitation.token_hash, hash_token(token)
    )
    if not has_token and not emailverify.is_verified(user):
        raise ForbiddenError("Confirm your email address or use the emailed invitation link")


async def accept(
    session: AsyncSession, invitation: Invitation, user: User, *, token: str | None = None
) -> GroupMember:
    """Take up an invitation, becoming a member at the role it offered."""
    _require_answerable(invitation, user, token=token)

    library = await session.get(Library, invitation.library_id)
    if library is None:  # pragma: no cover - defensive
        raise NotFoundError("No such library")
    library = await writes.lock_library(session, library)
    await _answer(session, invitation, user, ACCEPTED)
    existing = await session.scalar(
        select(GroupMember).where(
            GroupMember.library_id == invitation.library_id,
            GroupMember.user_id == user.id,
        )
    )
    if existing is None:
        existing = GroupMember(
            library_id=invitation.library_id,
            user_id=user.id,
            role=invitation.role,
            permission=invitation.permission,
        )
        session.add(existing)
        # A membership change like any other, so the roster every member's
        # client reads comes with a version of its own.
        await writes.bump_library_version(session, library)

    await session.commit()

    await notifications.mark_read_for_invitation(session, user, invitation.id)
    return existing


async def _answer(session: AsyncSession, invitation: Invitation, user: User, status: str) -> None:
    """Claim the current invitation; a revoked or reissued one cannot be answered."""
    claimed = await session.scalar(
        update(Invitation)
        .where(
            Invitation.id == invitation.id,
            Invitation.status == PENDING,
            Invitation.token_hash == invitation.token_hash,
            Invitation.expires >= _now(),
            # Turning one down needs nobody's authority.
            _backed() if status == ACCEPTED else true(),
        )
        .values(status=status, user_id=user.id, answered=_now())
        .returning(Invitation.id)
    )
    if claimed is None:
        raise ForbiddenError("That invitation has already been answered or changed")


async def decline(
    session: AsyncSession, invitation: Invitation, user: User, *, token: str | None = None
) -> None:
    """Turn an invitation down, without joining anything."""
    _require_answerable(invitation, user, token=token)

    await _answer(session, invitation, user, DECLINED)
    await session.commit()

    await notifications.mark_read_for_invitation(session, user, invitation.id)


async def revoke(session: AsyncSession, invitation: Invitation, actor: User) -> None:
    """Withdraw an invitation that has not been answered.

    Not one to an account named by username or id: its administrators are not
    shown it, so finding it by id must not tell them it exists either.
    """
    if invitation.email is None:
        raise NotFoundError("No such invitation")
    library = await session.get(Library, invitation.library_id)
    if library is None:  # pragma: no cover - defensive
        raise NotFoundError("No such library")
    await require_admin(session, library, actor)

    if invitation.status != PENDING:
        raise InvalidInputError("That invitation has already been answered")

    claimed = await session.scalar(
        update(Invitation)
        .where(Invitation.id == invitation.id, Invitation.status == PENDING)
        .values(status=REVOKED, answered=_now())
        .returning(Invitation.id)
    )
    if claimed is None:
        raise InvalidInputError("That invitation has already been answered")
    await session.commit()
