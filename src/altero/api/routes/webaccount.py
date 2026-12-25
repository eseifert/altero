"""Account settings, notifications and invitations, for the browser.

Same rules as the rest of ``/web``: cookie only, never an API key, and a CSRF
token on anything that changes something. On top of that, every endpoint here
that touches a credential makes the browser prove itself -- see
:mod:`altero.services.reauth` for what counts as proof and why a cookie alone
is not enough. A password is the usual proof and is what these bodies carry;
it is optional in the schema because an account may not have one.
"""

from typing import Annotated
from zoneinfo import available_timezones

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.background import BackgroundTask
from starlette.requests import Request
from starlette.responses import Response

from altero import serializers
from altero.api.deps import PathId, SessionDep
from altero.api.jsonbody import JsonRoute
from altero.api.jsonresponse import JSONResponse
from altero.api.local_auth import SsoOnlyDep, require_local_auth
from altero.api.routes.web import (
    AuthenticatedDep,
    CsrfDep,
    CurrentUserDep,
    _send_verification,
    _serialise,
)
from altero.errors import NotFoundError
from altero.models import ApiKey, Invitation, Library, Notification, ProfileVisibility, User
from altero.services import (
    account,
    auth,
    emailverify,
    federation,
    identityproviders,
    invitations,
    locales,
    logincodes,
    notifications,
    passwords,
    reauth,
    registrationpolicy,
)

router = APIRouter(prefix="/web", tags=["web"], route_class=JsonRoute)


class Profile(BaseModel):
    """What the profile section of the settings page can change.

    Both optional and each applied only when it is sent, because the two are
    separate decisions that happen to share a screen: renaming yourself is not
    a statement about who may read the page, and closing the page is not a
    reason to clear the name.
    """

    display_name: str | None = Field(default=None, alias="displayName")
    profile_visibility: ProfileVisibility | None = Field(default=None, alias="profileVisibility")


class Locale(BaseModel):
    """Both settings, either of which may be null to follow the browser."""

    language: str | None = None
    time_zone: str | None = Field(default=None, alias="timeZone")


# `currentPassword` is optional on every one of these, and optional means "an
# account that has no password can still get here" rather than "the proof is
# optional". What is not optional is the proof: without a password the session
# must have proved itself in the last few minutes -- see
# :mod:`altero.services.reauth`.
class PasswordChange(BaseModel):
    current_password: str | None = Field(default=None, alias="currentPassword")
    new_password: str = Field(alias="newPassword")
    #: Also remove API keys, passkeys, connected accounts and applications.
    revoke_credentials: bool = Field(default=False, alias="revokeCredentials")


class EmailChange(BaseModel):
    email: str
    current_password: str | None = Field(default=None, alias="currentPassword")


class Confirmation(BaseModel):
    code: str


class PasswordOnly(BaseModel):
    current_password: str | None = Field(default=None, alias="currentPassword")


class NewKey(BaseModel):
    name: str
    current_password: str | None = Field(default=None, alias="currentPassword")
    write: bool = True
    groups: bool = True


class InviteRequest(BaseModel):
    email: str
    role: str = "member"
    #: How far the membership goes; see :class:`~altero.models.MemberPermission`.
    permission: str = "inherit"


def _serialise_session(record, current_id: int) -> dict:  # type: ignore[no-untyped-def]
    return {
        "id": record.id,
        "userAgent": record.user_agent,
        "created": record.created.isoformat() + "Z",
        "lastSeen": record.last_seen.isoformat() + "Z",
        # So the interface can say "this device" rather than inviting someone
        # to sign themselves out without realising.
        "current": record.id == current_id,
    }


def _serialise_key(record: ApiKey) -> dict:
    """Render a key for the list, without the key.

    Only the last four characters. altero stores keys as it receives them, so
    the whole value could be shown -- which is exactly why it is not: doing so
    would turn a signed-in browser tab into a way of reading back every
    long-lived credential the account has, and the interface promises the same
    thing `altero key add` does, that the value is shown once.
    """
    return {
        "id": record.id,
        "name": record.name,
        "suffix": record.key[-4:],
        "created": record.created.isoformat() + "Z" if record.created else None,
        "lastUsed": record.last_used.isoformat() + "Z" if record.last_used else None,
        "lastAddress": record.last_address,
        "lastUserAgent": record.last_user_agent,
        "access": {
            "library": record.library_read,
            "write": record.library_write,
            "notes": record.notes_read,
            "files": record.files_read,
            "groups": record.all_groups_read,
            "groupsWrite": record.all_groups_write,
        },
    }


def _serialise_notification(record: Notification) -> dict:
    return {
        "id": record.id,
        "kind": record.kind,
        "subject": record.subject,
        "body": record.body,
        "invitationId": record.invitation_id,
        "created": record.created.isoformat() + "Z",
        "read": record.read is not None,
    }


async def serialise_invitation(session: AsyncSession, record: Invitation) -> dict:
    library = await session.get(Library, record.library_id)
    inviter = await session.get(User, record.invited_by)
    return {
        "id": record.id,
        "libraryId": record.library_id,
        "libraryName": library.name if library else "",
        "role": record.role,
        "permission": record.permission,
        "invitedBy": (inviter.display_name or inviter.username) if inviter else "",
        "status": record.status,
        "created": serializers.timestamp(record.created),
        "expires": serializers.timestamp(record.expires),
    }


# --------------------------------------------------------------------------
# The account itself
# --------------------------------------------------------------------------


@router.get("/account")
async def read_account(
    session: SessionDep, user: CurrentUserDep, record: AuthenticatedDep
) -> Response:
    """Everything the settings screen shows in one request."""
    return JSONResponse(
        {
            "user": _serialise(user),
            "totpEnabled": await account.is_totp_active(session, user),
            "emailCodesEnabled": await logincodes.is_enrolled(session, user),
            "sessions": [
                _serialise_session(entry, record.id)
                for entry in await account.list_sessions(session, user)
            ],
        }
    )


@router.get("/account/proof")
async def read_proof(
    sso_only: SsoOnlyDep, session: SessionDep, user: CurrentUserDep, record: AuthenticatedDep
) -> Response:
    """How this browser can prove itself, and whether it recently has.

    What a confirmation screen draws from: a password field only for an
    account that has one, and a way back through each directory the account
    signs in with -- the only proof an account the directory created can give.
    A directory is offered only where the account is connected to it, since
    re-authenticating anywhere else ends at "that is not yours".
    """
    linked = {entry.provider_id for entry in await federation.identities_for(session, user)}
    return JSONResponse(
        {
            "password": not sso_only and reauth.has_password(user),
            "fresh": reauth.is_fresh(record, sso_only=sso_only),
            "providers": [
                {"slug": provider.slug, "displayName": provider.display_name}
                for provider in await identityproviders.list_enabled(session)
                if provider.id in linked
            ],
        }
    )


@router.patch("/account")
async def update_account(
    session: SessionDep, user: CurrentUserDep, body: Profile, _csrf: CsrfDep
) -> Response:
    """Change the display name, who may see the profile page, or both."""
    if body.display_name is not None:
        await account.set_display_name(session, user, body.display_name)
    if body.profile_visibility is not None:
        await account.set_profile_visibility(session, user, body.profile_visibility)
    return JSONResponse({"user": _serialise(user)})


@router.put("/account/locale")
async def set_locale(
    session: SessionDep, user: CurrentUserDep, body: Locale, _csrf: CsrfDep
) -> Response:
    """Set the interface language and time zone.

    A `PUT` of both together rather than a patch of either: they are one
    decision about where the person is, and sending only one of them would
    leave the other's absence ambiguous between "unchanged" and "follow the
    browser".
    """
    await account.set_locale(session, user, language=body.language, time_zone=body.time_zone)
    return JSONResponse({"user": _serialise(user)})


@router.get("/account/locales")
async def list_locales() -> Response:
    """Return the languages on offer and the time zones accepted.

    The zone list comes from the server's own database so the settings screen
    cannot offer one the server would then refuse.
    """
    return JSONResponse(
        {
            "languages": [{"tag": tag, "name": name} for tag, name in locales.LANGUAGES.items()],
            "timeZones": sorted(available_timezones()),
        }
    )


@router.post("/account/proof", status_code=204, dependencies=[Depends(require_local_auth)])
async def give_proof(
    session: SessionDep,
    user: CurrentUserDep,
    record: AuthenticatedDep,
    body: PasswordOnly,
    _csrf: CsrfDep,
) -> Response:
    """Prove this browser with the account's password, for what comes next.

    For the one proof-gated step that is a navigation rather than a request
    able to carry the password itself: connecting an account at a directory,
    which starts by sending the browser there. The check is the one every
    other proof-gated operation makes.
    """
    await account.require_proof(session, user, record, password=body.current_password)
    return Response(status_code=204)


@router.post("/account/password", status_code=204, dependencies=[Depends(require_local_auth)])
async def change_password(
    request: Request,
    session: SessionDep,
    user: CurrentUserDep,
    record: AuthenticatedDep,
    body: PasswordChange,
    _csrf: CsrfDep,
) -> Response:
    await account.change_password(
        session,
        user,
        current_password=body.current_password,
        new_password=body.new_password,
        keep=record,
        record=record,
        notify=request.app.state.mailer.send,
        password_policy=passwords.PasswordPolicy.from_settings(request.app.state.settings),
        revoke_credentials=body.revoke_credentials,
    )
    return Response(status_code=204)


@router.post("/account/email", status_code=202, dependencies=[Depends(require_local_auth)])
async def change_email(
    request: Request,
    session: SessionDep,
    user: CurrentUserDep,
    record: AuthenticatedDep,
    body: EmailChange,
    _csrf: CsrfDep,
) -> Response:
    """Begin moving the account to another address.

    202: the address has not changed yet and will not until the link sent to it
    is followed.
    """
    await account.request_email_change(
        session,
        user,
        new_email=body.email,
        current_password=body.current_password,
        record=record,
        registration_policy=registrationpolicy.configured(request.app.state.settings),
        notify=request.app.state.mailer.send,
    )
    # Re-issued by _send_verification so that the mail carries the token; the
    # call above has already checked the password and the address.
    await _send_verification(request, session, user, body.email)
    return JSONResponse({"pending": body.email.strip().lower()}, status_code=202)


@router.post("/account/totp", status_code=201, dependencies=[Depends(require_local_auth)])
async def begin_totp(
    session: SessionDep,
    user: CurrentUserDep,
    record: AuthenticatedDep,
    body: PasswordOnly,
    _csrf: CsrfDep,
) -> Response:
    """Start enrolling an authenticator. Not yet required at sign-in.

    Only on proof, as turning on codes by email is: an authenticator somebody
    else enrolled at a borrowed browser would be the code the owner is asked
    for at their next sign-in, and one they do not have.
    """
    await account.require_proof(session, user, record, password=body.current_password)
    enrolment = await account.begin_totp_enrolment(session, user)
    return JSONResponse({"secret": enrolment.secret, "uri": enrolment.uri}, status_code=201)


@router.post("/account/totp/confirm", status_code=204, dependencies=[Depends(require_local_auth)])
async def confirm_totp(
    request: Request,
    session: SessionDep,
    user: CurrentUserDep,
    body: Confirmation,
    _csrf: CsrfDep,
) -> Response:
    await account.confirm_totp_enrolment(
        session, user, body.code, notify=request.app.state.mailer.send
    )
    return Response(status_code=204)


@router.post("/account/totp/disable", status_code=204, dependencies=[Depends(require_local_auth)])
async def disable_totp(
    request: Request,
    session: SessionDep,
    user: CurrentUserDep,
    record: AuthenticatedDep,
    body: PasswordOnly,
    _csrf: CsrfDep,
) -> Response:
    await account.disable_totp(
        session,
        user,
        current_password=body.current_password,
        record=record,
        notify=request.app.state.mailer.send,
    )
    return Response(status_code=204)


@router.post("/account/email-codes", status_code=204, dependencies=[Depends(require_local_auth)])
async def enable_email_codes(
    request: Request,
    session: SessionDep,
    user: CurrentUserDep,
    record: AuthenticatedDep,
    body: PasswordOnly,
    _csrf: CsrfDep,
) -> Response:
    """Take the second factor as a code sent to the account's address.

    One step rather than two, unlike enrolling an authenticator: there is no
    new secret whose working has to be proved, only an address that was
    confirmed before this could be turned on at all.
    """
    await account.enable_email_factor(
        session,
        user,
        current_password=body.current_password,
        record=record,
        notify=request.app.state.mailer.send,
    )
    return Response(status_code=204)


@router.delete("/account/email-codes", status_code=204, dependencies=[Depends(require_local_auth)])
async def disable_email_codes(
    request: Request,
    session: SessionDep,
    user: CurrentUserDep,
    record: AuthenticatedDep,
    body: PasswordOnly,
    _csrf: CsrfDep,
) -> Response:
    await account.disable_email_factor(
        session,
        user,
        current_password=body.current_password,
        record=record,
        notify=request.app.state.mailer.send,
    )
    return Response(status_code=204)


@router.delete("/account/sessions/{session_id}", status_code=204)
async def revoke_session(
    session: SessionDep,
    user: CurrentUserDep,
    record: AuthenticatedDep,
    session_id: PathId,
    _csrf: CsrfDep,
) -> Response:
    await account.revoke_session(session, user, session_id, current=record)
    return Response(status_code=204)


@router.post("/account/sessions/revoke-others", status_code=204)
async def revoke_other_sessions(
    session: SessionDep, user: CurrentUserDep, record: AuthenticatedDep, _csrf: CsrfDep
) -> Response:
    await account.revoke_other_sessions(session, user, keep=record)
    return Response(status_code=204)


@router.get("/account/keys")
async def list_keys(session: SessionDep, user: CurrentUserDep) -> Response:
    """List this account's API keys, masked."""
    return JSONResponse(
        {"keys": [_serialise_key(entry) for entry in await account.list_keys(session, user)]}
    )


@router.post("/account/keys", status_code=201)
async def create_key(
    request: Request,
    sso_only: SsoOnlyDep,
    session: SessionDep,
    user: CurrentUserDep,
    record: AuthenticatedDep,
    body: NewKey,
    _csrf: CsrfDep,
) -> Response:
    """Issue a key and return it in full, this once.

    The only response that ever carries a whole key. Everything afterwards --
    including the list above -- shows four characters.
    """
    created = await account.create_key(
        session,
        user,
        name=body.name,
        current_password=body.current_password,
        record=record,
        write=body.write,
        groups=body.groups,
        sso_only=sso_only,
        notify=request.app.state.mailer.send,
    )
    return JSONResponse({"key": created.key, "created": _serialise_key(created)}, status_code=201)


@router.delete("/account/keys/{key_id}", status_code=204)
async def revoke_key(
    session: SessionDep, user: CurrentUserDep, key_id: PathId, _csrf: CsrfDep
) -> Response:
    """Delete a key. No password: a leaked key has to be killable at once."""
    await account.revoke_key(session, user, key_id)
    return Response(status_code=204)


# --------------------------------------------------------------------------
# Notifications
# --------------------------------------------------------------------------


@router.get("/notifications")
async def list_notifications(
    session: SessionDep,
    user: CurrentUserDep,
    limit: Annotated[int, Query(ge=1, le=notifications.DEFAULT_LIMIT)] = 20,
) -> Response:
    return JSONResponse(
        {
            "unread": await notifications.unread_count(session, user),
            "notifications": [
                _serialise_notification(entry)
                for entry in await notifications.list_for(session, user, limit=limit)
            ],
            "invitations": [
                await serialise_invitation(session, entry)
                for entry in await invitations.pending_for_user(session, user)
            ],
        }
    )


@router.post("/notifications/{notification_id}/read", status_code=204)
async def mark_read(
    session: SessionDep, user: CurrentUserDep, notification_id: PathId, _csrf: CsrfDep
) -> Response:
    record = await session.get(Notification, notification_id)
    if record is None:
        raise HTTPException(status_code=404, detail="No such notification")
    await notifications.mark_read(session, record, user)
    return Response(status_code=204)


@router.post("/notifications/read-all", status_code=204)
async def mark_all_read(session: SessionDep, user: CurrentUserDep, _csrf: CsrfDep) -> Response:
    await notifications.mark_all_read(session, user)
    return Response(status_code=204)


# --------------------------------------------------------------------------
# Invitations
# --------------------------------------------------------------------------


async def _invitation_or_404(session: AsyncSession, invitation_id: int) -> Invitation:
    record = await session.get(Invitation, invitation_id)
    if record is None:
        raise NotFoundError("No such invitation")
    return record


@router.post("/invitations/{invitation_id}/accept")
async def accept_invitation(
    session: SessionDep, user: CurrentUserDep, invitation_id: PathId, _csrf: CsrfDep
) -> Response:
    record = await _invitation_or_404(session, invitation_id)
    await invitations.accept(session, record, user)
    return JSONResponse({"invitation": await serialise_invitation(session, record)})


@router.post("/invitations/{invitation_id}/decline")
async def decline_invitation(
    session: SessionDep, user: CurrentUserDep, invitation_id: PathId, _csrf: CsrfDep
) -> Response:
    record = await _invitation_or_404(session, invitation_id)
    await invitations.decline(session, record, user)
    return JSONResponse({"invitation": await serialise_invitation(session, record)})


async def _readable_or_404(session: AsyncSession, library_id: int, user: User) -> Library:
    """Return the library, or the same 404 for one ``user`` may not know of."""
    library = await session.get(Library, library_id)
    if library is None or not (await auth.user_access(session, library, user.id)).read:
        raise NotFoundError("No such library")
    return library


@router.post("/libraries/{library_id}/invitations", status_code=201)
async def invite_to_library(
    request: Request,
    session: SessionDep,
    user: CurrentUserDep,
    library_id: PathId,
    body: Annotated[InviteRequest, Body()],
    _csrf: CsrfDep,
) -> Response:
    """Invite an address to a group library. Administrators only.

    Every invitation is a mail to an address of the inviter's choosing, naming
    a group of the inviter's choosing, and anybody can make a group. So each
    is held to two budgets before anything is sent: the inviter's, and the
    address's, which no number of inviters can share out between them.
    """
    library = await _readable_or_404(session, library_id, user)

    record = await send_invitation(
        request,
        session,
        library=library,
        inviter=user,
        email=body.email,
        role=body.role,
        permission=body.permission,
    )
    return JSONResponse(
        {"invitation": await serialise_invitation(session, record)}, status_code=201
    )


async def send_invitation(
    request: Request,
    session: AsyncSession,
    *,
    library: Library,
    inviter: User,
    email: str,
    role: str,
    permission: str,
) -> Invitation:
    """Invite ``email`` and mail the link, within both budgets.

    Shared with ``POST /groups/<id>/users``, so that the API adds members the
    one way the browser does: by an invitation somebody has to accept.
    """
    # Asked first, so somebody who may not invite cannot spend an address's
    # budget and keep the group's real invitation from reaching it.
    await invitations.require_admin(session, library, inviter)
    await invitations.reserve_mail(session, inviter=inviter, email=email)
    record, token = await invitations.invite_with_token(
        session,
        library=library,
        inviter=inviter,
        email=email,
        role=role,
        permission=permission,
    )

    base = request.app.state.settings.public_url.rstrip("/")
    await request.app.state.mailer.send(
        _invitation_message(
            email, record, library, inviter, f"{base}/app/invitations#token={token}"
        )
    )
    return record


async def send_account_invitation(
    request: Request,
    session: AsyncSession,
    *,
    library: Library,
    inviter: User,
    user_id: int | None = None,
    username: str | None = None,
    role: str,
    permission: str,
) -> BackgroundTask | None:
    """Invite the account a username or id names, and mail it if it can be.

    Returns only the mail to send once the inviter has been answered, so that
    neither what they are told nor how long it takes depends on the account.
    Mailed only to a confirmed address and only through a relay: the
    log is the fallback for a missing relay, and would show the address to
    whoever reads it. The mail points to the notifications rather than carrying
    a token, since signing in to the account is what answers it.
    """
    record = await invitations.invite_account(
        session,
        library=library,
        inviter=inviter,
        user_id=user_id,
        username=username,
        role=role,
        permission=permission,
    )
    if record is None or record.user_id is None:
        return None
    invited = await session.get(User, record.user_id)
    settings = request.app.state.settings
    if (
        invited is None
        or invited.email is None
        or not emailverify.is_verified(invited)
        or not (settings.smtp_url and settings.public_url)
    ):
        return None
    return BackgroundTask(
        request.app.state.mailer.send,
        _invitation_message(
            invited.email,
            record,
            library,
            inviter,
            f"{settings.public_url.rstrip('/')}/app/notifications",
            footer="Sign in to accept or decline it.\n",
        ),
    )


def _invitation_message(  # type: ignore[no-untyped-def]
    to: str,
    record: Invitation,
    library: Library,
    inviter: User,
    link: str,
    *,
    footer: str = (
        "If you already have an account here, the invitation is also "
        "waiting in your notifications.\n"
    ),
):
    from altero.services.mail import Message

    who = inviter.display_name or inviter.username
    return Message(
        to=to,
        subject=f"{who} invited you to “{library.name}” on altero",
        body=(
            f"{who} has invited you to join the group library “{library.name}” "
            f"as {invitations.described(record.role, record.permission)}.\n\n"
            f"    {link}\n\n"
            f"{footer}"
        ),
    )


@router.get("/libraries/{library_id}/invitations")
async def list_library_invitations(
    session: SessionDep, user: CurrentUserDep, library_id: PathId
) -> Response:
    """Outstanding invitations for a group. Administrators only."""
    library = await _readable_or_404(session, library_id, user)
    await invitations.require_admin(session, library, user)

    return JSONResponse(
        {
            "invitations": [
                await serialise_invitation(session, entry)
                for entry in await invitations.pending_for_library(session, library)
            ]
        }
    )
