"""Group endpoints: reading a group, and administering one.

Reading is upstream's. Administering is not, quite. Upstream serves
``POST /groups`` and ``POST /groups/<id>/users`` behind
``$this->permissions->isSuper()``, which no API key can satisfy, with **XML**
bodies parsed by ``new SimpleXMLElement($this->body)``. It is zotero.org's
administrative back door rather than part of the API a client uses, and the
Zotero client never calls it.

altero serves the same paths with the credential the rest of the v3 API uses
and the body format the rest of the v3 API uses: an API key, and JSON in the
shape ``GET /groups/<id>`` already returns, so what was read can be sent back.
``docs/compatibility.md`` records the divergence and why inventing a superuser
credential was not the alternative.

Two rules decide who may do what. A key must be **allowed to write** to the
group, and its owner must be an **administrator** of it -- the two are separate
because putting items in a library and deciding who else may are separate
things. Handing the group on and deleting it need the owner, since both end
the group as its members know it.
"""

from typing import Any

from fastapi import APIRouter
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request
from starlette.responses import Response

from altero import serializers
from altero.api.deps import (
    MAX_ID,
    ApiKeyDep,
    BaseUrlDep,
    LibraryDep,
    PathId,
    SessionDep,
    get_credential,
    lock_and_authenticate,
)
from altero.api.jsonbody import read_json
from altero.api.jsonresponse import JSONResponse
from altero.api.responses import library_headers, object_response
from altero.api.routes.webaccount import (
    send_account_invitation,
    send_invitation,
    serialise_invitation,
)
from altero.errors import ForbiddenError, InvalidInputError, NotFoundError
from altero.models import (
    Group,
    GroupMember,
    Library,
    LibraryType,
    MemberPermission,
    User,
)
from altero.pagination import build_page_links, format_link_header, self_url
from altero.query import Direction, Format, parse_list_query
from altero.services import auth, groups, writes

router = APIRouter(tags=["groups"])


def _member_payload(user: User, member: GroupMember) -> dict[str, Any]:
    """Render one member.

    A shape of altero's own: upstream answers ``403`` here to anything an API
    key can present, so there is nothing to copy. It names the account the way
    ``/keys/<key>`` does, so the two read alike.

    ``permission`` is altero's too, and the group JSON beside it says nothing
    about anybody's -- ``libraryEditing`` there is what *the requester* may do,
    and its ``admins`` and ``members`` are bare ids, there for the client to
    find itself in. This is the roster with names, and only a member of the
    group can read it.
    """
    return {
        "id": user.id,
        "username": user.username,
        "displayName": user.display_name,
        "role": member.role,
        "permission": auth.member_permission(member),
    }


async def _writer(
    session: AsyncSession, library: Library, api_key: auth.Credential | None
) -> auth.Credential:
    """Return the key, requiring that it may write to this group at all.

    Separate from the admin check and made first, so that a read-only key is
    told it cannot write rather than that it is not an administrator -- which
    would be misleading for somebody who is one.
    """
    if api_key is None:
        raise ForbiddenError("Forbidden")
    if library.type is not LibraryType.GROUP:
        raise InvalidInputError("Only a group library has members")

    access = await auth.get_access(session, library, api_key)
    if not access.write:
        raise ForbiddenError("This key may not write to this group")
    # A group's metadata and its membership are the group's shape, so a
    # credential confined to some of its collections is held to the same line
    # here as it is on the library's collections and saved searches: a grant to
    # one collection is not a grant to decide who is in the group.
    access.require_change_structure()
    return api_key


async def _admin(session: AsyncSession, library: Library, api_key: auth.Credential | None) -> User:
    """Return the account administering this group through ``api_key``."""
    key = await _writer(session, library, api_key)
    await groups.require_admin(session, library, key.user_id)
    return await auth.get_user(session, key.user_id)


async def _lock_as_admin(
    request: Request, session: AsyncSession, library: Library
) -> tuple[Library, auth.Credential | None, User]:
    """Lock the group once the body has arrived, and ask again who administers it."""
    library, api_key = await lock_and_authenticate(request, session, library)
    return library, api_key, await _admin(session, library, api_key)


def _administers(member: GroupMember | None) -> bool:
    """Whether a membership is upstream's ``owner`` or ``admin``.

    altero stores the owner as an administrator, so one role answers both.
    """
    return member is not None and member.role == "admin"


async def _rendered(
    session: AsyncSession,
    library: Library,
    base_url: str,
    api_key: auth.Credential | None = None,
    group: Group | None = None,
) -> dict[str, Any]:
    """Render the group as *this* requester sees it.

    Two properties differ between requesters, so every route that renders a
    group has to say who is asking: ``libraryEditing`` --
    :func:`altero.services.groups.editing_for` says why -- and the roster, which
    only a member is shown.
    """
    group = group or await groups.get_group(session, library)
    member = (
        await groups.membership(session, library, api_key.user_id) if api_key is not None else None
    )
    roster = (await groups.rosters(session, [library.id]))[library.id] if member else []
    return serializers.group(
        library,
        group,
        base_url,
        library_editing=groups.editing_for(group, member),
        roster=roster,
        is_admin=_administers(member) if api_key is not None else None,
    )


async def _body(request: Request) -> dict[str, Any]:
    try:
        payload = await read_json(request)
    except ValueError:
        raise InvalidInputError("Uploaded data must be a JSON object") from None
    return groups.group_payload(payload)


@router.get("/groups/{group_id}")
async def get_group(
    session: SessionDep,
    library: LibraryDep,
    api_key: ApiKeyDep,
    base_url: BaseUrlDep,
) -> Response:
    """Return one group's metadata.

    Readable by anyone who may read the library, which for a public group is
    anyone at all. A group the caller may not read answers 404 rather than 403,
    which is what upstream's `canAccess` check does: a stranger learns nothing
    about which private groups exist.
    """
    try:
        await auth.require_read(session, library, api_key)
    except ForbiddenError:
        raise NotFoundError("Group not found") from None

    return object_response(await _rendered(session, library, base_url, api_key), library.version)


@router.get("/users/{user_id}/groups")
async def list_user_groups(
    user_id: PathId,
    request: Request,
    session: SessionDep,
    api_key: ApiKeyDep,
    base_url: BaseUrlDep,
) -> Response:
    """Return the groups a user belongs to.

    Only the user themselves may list their groups.

    ``format=versions`` answers with group id to version rather than the
    listing, because that is the first thing the client asks for every sync and
    it iterates the answer by key. Handed the JSON array instead, it reads
    array indices as group ids and the sync stops at group ``0``. The version is
    the library's, which is the one ``GET /groups/<id>`` reports, so the client
    compares like with like when deciding whether to fetch the group again.
    """
    if api_key is None or api_key.user_id != user_id:
        raise ForbiddenError("Forbidden")

    await auth.get_user(session, user_id)
    memberships = await groups.list_groups_for_user(session, user_id)

    if (resources := api_key.resources) is not None:
        # A resource-scoped grant names the group libraries it reaches, so this
        # lists those and no others. Without it an application given one group
        # would still be handed the id, name and description of every group its
        # owner belongs to -- which is the leak the grant was made to close, and
        # it would happen on the first request of every sync.
        memberships = [entry for entry in memberships if entry[0].id in resources.libraries]
    # Nor any group the credential may not read, as upstream's getAllAdvanced
    # leaves out a group the key cannot view: its name, description and members
    # are the group's, and a key withheld from it should not learn them.
    # The groups that are left are named by the grant, if it names any, so no
    # confinement narrows them further; the membership and group come with
    # each, and the key's overrides are read for all of them at once.
    overrides = await auth.get_group_overrides(
        session, api_key, [library.id for library, _, _ in memberships]
    )
    memberships = [
        (library, group, member)
        for library, group, member in memberships
        if auth.access_for(library, api_key, overrides.get(library.id), member, group).read
    ]

    query = parse_list_query(
        list(request.query_params.multi_items()),
        sort_fields=frozenset({"id", "title"}),
        default_sort="id",
        formats=frozenset({Format.JSON, Format.VERSIONS}),
    )
    memberships.sort(
        key=lambda entry: entry[1].name if query.sort == "title" else entry[0].owner_id,
        reverse=query.direction == Direction.DESCENDING,
    )
    total = len(memberships)
    own = self_url(str(request.url), request.query_params.multi_items())
    links = {"self": own} | build_page_links(
        str(request.url).split("?")[0], query.raw, query.start, query.limit, total
    )
    headers = {"Total-Results": str(total), "Link": format_link_header(links)}
    memberships = memberships[query.start : query.start + query.limit if query.limit else None]
    if query.response_format is Format.VERSIONS:
        return JSONResponse(
            {str(library.owner_id): library.version for library, _, _ in memberships},
            headers=headers,
        )

    rosters = await groups.rosters(session, [library.id for library, _, _ in memberships])
    return JSONResponse(
        [
            serializers.group(
                library,
                group,
                base_url,
                library_editing=groups.editing_for(group, member),
                roster=rosters[library.id],
                is_admin=_administers(member),
            )
            for library, group, member in memberships
        ],
        headers=headers,
    )


@router.post("/groups", status_code=201)
async def create_group(
    request: Request,
    session: SessionDep,
    api_key: ApiKeyDep,
    base_url: BaseUrlDep,
) -> Response:
    """Create a group owned by the account the key belongs to.

    A key that may not write to its owner's own library may not create one
    either: creating a group is the account acting on its own data, and a
    read-only credential is not the account acting.
    """
    if api_key is None:
        raise ForbiddenError("Forbidden")

    personal = await auth.get_library(session, LibraryType.USER, api_key.user_id)
    access = await auth.get_access(session, personal, api_key)
    if not access.write:
        raise ForbiddenError("This key may not create groups")
    # Confined to some collections is confined: making a whole new library is
    # the widest thing this credential could be asked to do, and it is not what
    # a grant to a collection was given for.
    access.require_change_structure()

    owner = await auth.get_user(session, api_key.user_id)
    await session.commit()  # a slow body must not hold the connection
    payload = await _body(request)
    library, group = await groups.create_group(session, owner=owner, payload=payload)
    await session.commit()

    return JSONResponse(
        await _rendered(session, library, base_url, api_key, group),
        status_code=201,
        headers=library_headers(library.version),
    )


@router.put("/groups/{group_id}")
async def replace_group(
    request: Request,
    session: SessionDep,
    library: LibraryDep,
    api_key: ApiKeyDep,
    base_url: BaseUrlDep,
) -> Response:
    """Replace a group's metadata. Properties left out are reset."""
    return await _write_group(request, session, library, api_key, base_url, replace=True)


@router.patch("/groups/{group_id}")
async def update_group(
    request: Request,
    session: SessionDep,
    library: LibraryDep,
    api_key: ApiKeyDep,
    base_url: BaseUrlDep,
) -> Response:
    """Change a group's metadata in place. Properties left out are untouched."""
    return await _write_group(request, session, library, api_key, base_url, replace=False)


async def _write_group(
    request: Request,
    session: AsyncSession,
    library: Library,
    api_key: auth.Credential | None,
    base_url: str,
    *,
    replace: bool,
) -> Response:
    """Apply a metadata write. Administrators only.

    The library's version moves, as it does for any other write: the group's
    name is what the ``library`` block of every object in it reports, so a
    client that has not noticed the change is showing the old one.
    """
    await _admin(session, library, api_key)
    await session.commit()  # a slow body must not hold the connection
    payload = await _body(request)

    library, api_key, actor = await _lock_as_admin(request, session, library)
    group = await groups.get_group(session, library)
    await groups.update_group(session, library, group, payload, actor=actor, replace=replace)
    version = await writes.bump_library_version(session, library)
    await session.commit()

    return object_response(await _rendered(session, library, base_url, api_key, group), version)


@router.delete("/groups/{group_id}", status_code=204)
async def delete_group(
    session: SessionDep,
    library: LibraryDep,
    api_key: ApiKeyDep,
) -> Response:
    """Delete a group and everything in it. The owner only.

    There is no undo and no trash: a group is a library, and the trash is
    inside a library rather than around one. The owner is the only person who
    can reach this, which is the whole of the protection.
    """
    key = await _writer(session, library, api_key)
    await groups.require_owner(session, library, key.user_id)

    await groups.delete_group(session, library)
    await session.commit()
    return Response(status_code=204)


@router.get("/groups/{group_id}/users")
async def list_group_users(
    session: SessionDep,
    library: LibraryDep,
    api_key: ApiKeyDep,
) -> Response:
    """List the group's members. Members only.

    Who else is in a group is not public even when the library is: a public
    group publishes its contents, not the addresses of the people who made it.
    """
    if api_key is None or library.type is not LibraryType.GROUP:
        raise NotFoundError("Group not found")
    if await groups.membership(session, library, api_key.user_id) is None:
        raise NotFoundError("Group not found")
    if not (await auth.get_access(session, library, api_key)).read:
        raise NotFoundError("Group not found")

    return JSONResponse(
        [
            _member_payload(user, member)
            for user, member in await groups.list_members(session, library)
        ],
        headers=library_headers(library.version),
    )


@router.post("/groups/{group_id}/users", status_code=202)
async def invite_group_user(
    request: Request,
    session: SessionDep,
    library: LibraryDep,
    api_key: ApiKeyDep,
) -> Response:
    """Invite somebody to the group. Administrators only.

    By address, exactly as the browser invites: the same budgets, the same mail,
    and nobody is a member until they accept. Or by ``username`` or ``userID``,
    for an inviter with no address to send to: an invitation to that account,
    which it answers in its notifications. Never added outright, which let
    anybody -- anybody can make a group -- put any account into a library its
    "all groups" key would then sync.

    The answer is the same whether or not the address belongs to an account.
    For an account named, it is empty, whether or not the account exists:
    returning the invitation would say that it does, and whose name an id is.
    """
    await _admin(session, library, api_key)
    await session.commit()  # a slow body must not hold the connection
    payload = await read_json(request)
    # Asked again, as the body took as long as its sender liked. Not under the
    # library's lock: sending mail is no reason to hold up everybody's writes.
    session.expunge_all()
    library = await auth.get_library(session, library.type, library.owner_id)
    api_key = await auth.authenticate(session, get_credential(request))
    inviter = await _admin(session, library, api_key)
    if not isinstance(payload, dict):
        raise InvalidInputError("Uploaded data must be a JSON object")
    named = [name for name in ("email", "username", "userID") if name in payload]
    if len(named) != 1:
        raise InvalidInputError("Exactly one of 'email', 'username' or 'userID' is required")
    role = str(payload.get("role", "member"))
    permission = str(payload.get("permission", MemberPermission.INHERIT.value))

    if named == ["email"]:
        email = payload["email"]
        if not isinstance(email, str) or not email.strip():
            raise InvalidInputError("'email' must be an address")
        record = await send_invitation(
            request,
            session,
            library=library,
            inviter=inviter,
            email=email,
            role=role,
            permission=permission,
        )
        return JSONResponse(
            {"invitation": await serialise_invitation(session, record)},
            status_code=202,
            headers=library_headers(library.version),
        )

    user_id = payload.get("userID")
    username = payload.get("username")
    if named == ["userID"]:
        # A boolean is an int to Python, and `true` named user 1.
        if isinstance(user_id, bool) or not isinstance(user_id, int) or not 0 < user_id <= MAX_ID:
            raise InvalidInputError("'userID' must be a user id")
    elif not isinstance(username, str) or not username.strip():
        raise InvalidInputError("'username' must be a username")

    mail = await send_account_invitation(
        request,
        session,
        library=library,
        inviter=inviter,
        user_id=user_id,
        username=username,
        role=role,
        permission=permission,
    )
    return Response(status_code=202, headers=library_headers(library.version), background=mail)


async def _member(session: AsyncSession, library: Library, member_id: int) -> User:
    """Return the member ``member_id`` names.

    The same answer for an account outside the group as for an id nobody holds,
    which would otherwise tell an administrator the username behind any id.
    """
    if await groups.membership(session, library, member_id) is None:
        raise NotFoundError("Not a member of this group")
    return await auth.get_user(session, member_id)


@router.put("/groups/{group_id}/users/{member_id}")
async def set_group_user_role(
    member_id: PathId,
    request: Request,
    session: SessionDep,
    library: LibraryDep,
    api_key: ApiKeyDep,
) -> Response:
    """Change what one member may do. Administrators only."""
    await _admin(session, library, api_key)
    await session.commit()  # a slow body must not hold the connection
    payload = await read_json(request)
    if not isinstance(payload, dict) or not {"role", "permission"} & set(payload):
        raise InvalidInputError("'role' or 'permission' is required")

    library, _, _ = await _lock_as_admin(request, session, library)
    user = await _member(session, library, member_id)

    # Role first, because promoting somebody clears their permission: a request
    # carrying both then ends on the permission it asked for rather than on the
    # `inherit` the promotion left behind.
    member = None
    if "role" in payload:
        member = await groups.set_role(session, library, user, str(payload["role"]))
    if "permission" in payload:
        member = await groups.set_permission(session, library, user, str(payload["permission"]))
    assert member is not None  # one of the two was present

    version = await writes.bump_library_version(session, library)
    await session.commit()

    return JSONResponse(_member_payload(user, member), headers=library_headers(version))


@router.delete("/groups/{group_id}/users/{member_id}", status_code=204)
async def remove_group_user(
    member_id: PathId,
    session: SessionDep,
    library: LibraryDep,
    api_key: ApiKeyDep,
) -> Response:
    """Take somebody out of the group.

    An administrator may remove anybody but the owner; anybody may remove
    themselves. Leaving a group is not an administrative act, and a member who
    had to ask permission to leave would be in a group they cannot get out of.
    """
    key = await _writer(session, library, api_key)
    if key.user_id != member_id:
        await groups.require_admin(session, library, key.user_id)

    user = await _member(session, library, member_id)
    library = await writes.lock_library(session, library)
    await groups.remove_member(session, library, user)
    version = await writes.bump_library_version(session, library)
    await session.commit()

    return Response(status_code=204, headers=library_headers(version))
