"""FastAPI dependencies.

These adapt HTTP requests to the service layer: they pull credentials and path
parameters out of the request and hand plain values to :mod:`altero.services`.
"""

import re
from collections.abc import AsyncIterator
from typing import Annotated
from urllib.parse import unquote_plus

from fastapi import Depends
from pydantic import BeforeValidator
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.convertors import StringConvertor, register_url_convertor
from starlette.requests import Request

from altero.errors import ForbiddenError, InvalidInputError, NotFoundError
from altero.models import Library, LibraryType
from altero.services import auth, keyusage, writes

#: Header carrying the API key, as documented for the v3 API.
API_KEY_HEADER = "Zotero-API-Key"

#: Query parameter carrying the API key. Deprecated, but still supported.
API_KEY_PARAM = "key"


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """Yield a database session bound to the running application."""
    async for session in request.app.state.database.session():
        yield session


#: Closed when the route returns rather than once the response has been sent.
#: A response that streams -- an attachment of up to a gigabyte, an archive --
#: would otherwise hold a pooled connection, and on PostgreSQL an open
#: transaction, for as long as the client takes to read it. Nothing reads the
#: session after the route: every response body is built from plain values or
#: a file.
SessionDep = Annotated[AsyncSession, Depends(get_session, scope="function")]


def get_credential(request: Request) -> str | None:
    """Return the API key supplied with the request, by any of the three means."""
    if credential := request.headers.get(API_KEY_HEADER):
        return credential

    authorization = request.headers.get("Authorization", "")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() == "bearer" and token:
        return token.strip()

    return request.query_params.get(API_KEY_PARAM)


def refuse_key_in_url(request: Request) -> None:
    """Refuse an API key in a file request's URL, before looking at it.

    A file URL is the one a person shares -- pasted into a page as a download
    link -- and with the key in it, everybody who follows it holds the key's
    whole access. Upstream refuses it even beside the header (dataserver
    a30cfee), so a link that still carries one fails rather than working by
    accident.
    """
    if API_KEY_PARAM in request.query_params:
        raise InvalidInputError(
            "API keys cannot be passed in the URL for file requests. Use the Zotero-API-Key header."
        )


async def get_api_key(request: Request, session: SessionDep) -> auth.Credential | None:
    """Return what this request proved, or ``None`` for an anonymous one.

    An API key and an OAuth access token both resolve to
    :class:`~altero.services.auth.Credential`, so nothing downstream has to know
    which was presented -- see :func:`altero.services.auth.authenticate`.
    """
    header = request.headers.get(API_KEY_HEADER)
    query = request.query_params.get(API_KEY_PARAM)
    if header and query is not None and query != header:
        # Upstream's answer: neither is preferred over the other.
        raise InvalidInputError("Zotero-API-Key header and 'key' parameter differ")
    presented = get_credential(request)
    credential = await auth.authenticate(session, presented)
    if credential is not None:
        # Hand the request's connection back before the bookkeeping write asks
        # the pool for one of its own. Holding one while waiting for another
        # is a deadlock once every pooled connection is held that way, which a
        # burst of requests after a quiet minute arranged. Nothing has been
        # written yet -- this runs before any route takes a lock -- and loaded
        # objects stay usable, as the factory does not expire them on commit.
        await session.commit()
        await _record_use(request, credential)
        if presented:
            # From now on it is counted on its own rather than with every
            # request from its address; see altero.api.ratelimit.
            request.app.state.rate_limiter.vouch(presented)
    return credential


async def _record_use(request: Request, credential: auth.Credential) -> None:
    """Note when and where this key was used, for the key list to show.

    In a session of its own. Sharing the request's would commit whatever it has
    open, which on a write path is a transaction holding a row lock on the
    library -- the one thing in this application that must not be broken up.

    Only a key has somewhere to record this. An OAuth token's last use is not
    tracked, because what a person revokes is the application rather than the
    token, and ``/web/oauth/authorizations`` counts live tokens instead.
    """
    if credential.key_id is None:
        return

    async with request.app.state.database.session_factory() as bookkeeping:
        await keyusage.record(
            bookkeeping,
            credential.key_id,
            address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
        )


ApiKeyDep = Annotated[auth.Credential | None, Depends(get_api_key)]


async def get_library(request: Request, session: SessionDep) -> Library:
    """Return the library addressed by the route's ``/users`` or ``/groups`` prefix."""
    path_params = request.path_params
    if "user_id" in path_params:
        library_type, owner_id = LibraryType.USER, path_params["user_id"]
    elif "group_id" in path_params:
        library_type, owner_id = LibraryType.GROUP, path_params["group_id"]
    else:  # pragma: no cover - a route without a library prefix must not use this
        raise NotFoundError("Not found")

    return await auth.get_library(session, library_type, _path_id(owner_id))


#: The largest id a library's owner can have.
MAX_ID = 2**31 - 1


def _path_id(value: object) -> int:
    """Return the id a path names, or raise :class:`NotFoundError`.

    Not a number, or past what an id column holds -- 32 bits on PostgreSQL --
    names nothing: a 404, not the 500 that converting or comparing it was.
    """
    text = str(value)
    if not (text.isascii() and text.isdigit()) or len(text) > 10 or int(text) > MAX_ID:
        raise NotFoundError("Not found")
    return int(text)


#: An id in a route's path, held to :func:`_path_id`. Raising anything but a
#: ``ValueError`` from a validator leaves it to propagate, so this is a 404
#: rather than the 400 FastAPI answers a parameter that fails validation with.
PathId = Annotated[int, BeforeValidator(_path_id)]


LibraryDep = Annotated[Library, Depends(get_library)]


async def get_access(library: LibraryDep, api_key: ApiKeyDep, session: SessionDep) -> auth.Access:
    """Return what this request may do to the library it addresses.

    A dependency of its own so that a route can ask what it is allowed to write
    -- which for a restricted group member depends on the object in hand -- and
    still resolve it once. FastAPI caches a dependency per request, so the three
    below and the route itself share this one answer rather than each asking the
    database again; ``tests/test_query_counts.py`` is what notices if that stops
    being true.
    """
    return await auth.get_access(session, library, api_key)


AccessDep = Annotated[auth.Access, Depends(get_access)]


async def get_readable_library(library: LibraryDep, access: AccessDep) -> Library:
    """Return the addressed library, requiring read access to it."""
    if not access.read:
        raise ForbiddenError("Forbidden")
    return library


ReadableLibraryDep = Annotated[Library, Depends(get_readable_library)]


async def get_file_readable_library(library: LibraryDep, access: AccessDep) -> Library:
    """Return the addressed library, requiring the right to read files in it.

    Separate from reading the library because a credential says separately
    whether it may have the bytes: an API key carries a ``files`` permission and
    an OAuth token asks for ``files.read``. The attachment *item* stays readable
    either way -- what it says about a file is metadata, and only the file is
    withheld.
    """
    if not access.read:
        raise ForbiddenError("Forbidden")
    if not access.files:
        raise ForbiddenError("This credential cannot read files in this library")
    return library


FileReadableLibraryDep = Annotated[Library, Depends(get_file_readable_library)]


async def get_writable_library(
    library: LibraryDep, access: AccessDep, session: SessionDep
) -> Library:
    """Return the addressed library, requiring write access to it.

    Write access to the library, which is not the same as permission to make
    any particular write: a member restricted to adding, or to their own items,
    passes here and is refused further in, where what they are writing is known.

    The transaction ends here. Finding out what may be done to a group takes
    queries of its own, and the body that comes next takes as long as its
    sender likes: a connection held for it is one nobody else can have.
    """
    if not access.write:
        raise ForbiddenError("Forbidden")
    await session.commit()
    return library


WritableLibraryDep = Annotated[Library, Depends(get_writable_library)]


async def lock_and_authenticate(
    request: Request, session: AsyncSession, library: Library
) -> tuple[Library, auth.Credential | None]:
    """Lock the library, and look again at who is asking.

    For a route that has waited for its body. How long that takes is the
    sender's choice, so the credential may have been revoked meanwhile, its
    account suspended, or its owner removed from the group. What was found
    before the body is forgotten first: the session would return it unchanged.
    The answer under the lock is the one that counts, because whoever changes
    a membership takes the same lock.
    """
    session.expunge_all()
    library = await writes.lock_library(session, library)
    return library, await auth.authenticate(session, get_credential(request))


async def lock_writable(
    request: Request, session: AsyncSession, library: Library
) -> tuple[Library, auth.Access]:
    """Lock the library for a write whose body has arrived, if it is still allowed.

    Raises:
        ForbiddenError: The request may not write to the library any more.
    """
    library, credential = await lock_and_authenticate(request, session, library)
    access = await auth.get_access(session, library, credential)
    if not access.write:
        raise ForbiddenError("Forbidden")
    return library, access


async def get_file_writable_library(
    library: LibraryDep, access: AccessDep, api_key: ApiKeyDep, session: SessionDep
) -> Library:
    """Return the addressed library, requiring the right to put files in it.

    Separate from write access because a group says separately who may upload
    -- see :func:`altero.services.auth.require_file_write`. It ends the
    transaction as :func:`get_writable_library` does.
    """
    await auth.require_file_write(session, library, api_key, access)
    await session.commit()
    return library


FileWritableLibraryDep = Annotated[Library, Depends(get_file_writable_library)]


def query_params(request: Request) -> list[tuple[str, str]]:
    """Return a listing request's parameters, with the format its headers ask for.

    A client listing ``application/atom+xml`` in ``Accept`` is served Atom
    unless ``format`` names something, as upstream does. Like upstream, only
    the bare media type counts, not one carrying a quality or a wildcard.
    """
    params = list(request.query_params.multi_items())
    # Split plainly: an expression taking the spaces around a comma with it
    # tried a long run of them from every place in it.
    accepted = [entry.strip() for entry in request.headers.get("accept", "").split(",")]
    if "application/atom+xml" in accepted and not request.query_params.get("format"):
        params.append(("format", "atom"))
    return params


def get_base_url(request: Request) -> str:
    """Prefer the public URL over the address a reverse proxy connected to."""
    configured = request.app.state.settings.public_url.rstrip("/")
    return configured or str(request.base_url).rstrip("/")


BaseUrlDep = Annotated[str, Depends(get_base_url)]


def get_upload_limit(request: Request) -> int:
    """Return the largest file an upload may carry, in bytes.

    A dependency rather than a read of the settings where it is needed, so that
    every door a file comes in by asks the same question -- and a test can make
    the answer ten bytes without sending a gigabyte.
    """
    return request.app.state.settings.max_upload_bytes


UploadLimitDep = Annotated[int, Depends(get_upload_limit)]


class _TagNameConvertor(StringConvertor):
    """A path's last segment that may hold a ``/`` of its own.

    The server decodes ``%2F`` before a route is matched, so the plain
    convertor saw a tag named ``a/b`` as two segments and matched nothing.
    Starlette's ``path`` would also match the empty name of ``/tags/``.
    """

    regex = ".+"


register_url_convertor("tagname", _TagNameConvertor())

#: The still-encoded tag name in the path of a v3 request.
_RAW_TAG_NAME = re.compile(rb"/(?:users|groups)/[^/]+/tags/(.+)")


def get_tag_name(request: Request) -> str:
    """Return the tag a v3 path names, reading ``+`` as a space.

    As upstream's router does, and as the ``self`` link of a tag writes it. The
    path the server decoded no longer tells ``+`` from ``%2B``, so the name is
    read from the path as it was sent.
    """
    sent = _RAW_TAG_NAME.search(request.scope.get("raw_path") or b"")
    if sent is None:
        return str(request.path_params["tag_name"])
    return unquote_plus(sent.group(1).decode("latin-1"))


TagNameDep = Annotated[str, Depends(get_tag_name)]
