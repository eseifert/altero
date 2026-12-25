"""The shared shape of a multi-object write request."""

from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request
from starlette.responses import Response

from altero.api.deps import lock_writable
from altero.api.errors import status_for
from altero.api.jsonbody import read_json
from altero.api.jsonresponse import JSONResponse
from altero.api.responses import library_headers
from altero.errors import AlteroError
from altero.models import ActivityKind, Library
from altero.services import groupactivity, writes
from altero.services.auth import Access

#: Saves one object, with what the request may do, and returns its serialized
#: form, or ``None`` if the object was already exactly what was sent.
Saver = Callable[
    [AsyncSession, Library, Access, dict[str, Any], int], Awaitable[dict[str, Any] | None]
]


def _partition(results: writes.WriteResults) -> tuple[list[str], list[str]]:
    """Split the written objects into the changed and the trashed, by key.

    Trashing is a field change on the wire, but it is what a person means by
    deleting and it is the event a member subscribes to separately, so the two
    are told apart here by what was actually written.
    """
    changed: list[str] = []
    trashed: list[str] = []
    for rendered in results.successful.values():
        data = rendered.get("data") or {}
        key = str(rendered.get("key") or "")
        if not key:
            continue
        (trashed if data.get("deleted") else changed).append(key)
    return changed, trashed


async def batch_write(
    request: Request,
    session: AsyncSession,
    library: Library,
    save: Saver,
    *,
    object_type: str,
    require_version: bool = False,
    kind: ActivityKind | None = None,
    actor_id: int | None = None,
) -> Response:
    """Apply a batch of objects and answer with the per-object report.

    Each object is applied inside a savepoint so that one rejection does not
    take the rest of the batch with it. A request in which nothing succeeded
    leaves the library version where it was.

    Args:
        object_type: What upstream calls an entry, to name one that is not
            an object: ``item``, ``collection``, ``search`` or ``full-text``.
        require_version: Whether ``If-Unmodified-Since-Version`` must be
            supplied. The full-text upload requires it; the object writes accept
            a request without one.
        kind: What a member subscribing to this library would call what was
            written. ``None`` records nothing, which is right for a write that
            nobody would want a notification about.
        actor_id: Who is writing, for the digest to name.
    """
    payloads = writes.parse_object_list(await read_json(request))

    # Lock first, so the version this request checks is the one it goes on to
    # change.
    library, access = await lock_writable(request, session, library)
    expected = writes.parse_version_header(request.headers.get("If-Unmodified-Since-Version"))
    writes.check_library_version(library, expected, required=require_version)

    await writes.claim_write_token(session, library, request.headers.get("Zotero-Write-Token"))

    results = writes.WriteResults()
    # Held as a plain int: after a rollback the ORM object is expired, and
    # reading an attribute off it would trigger a lazy load with no session.
    previous_version = library.version
    version = await writes.bump_library_version(session, library)

    # Applied in the order sent, so an object may refer to one created earlier
    # in the same request.
    for index, payload in enumerate(payloads):
        if not isinstance(payload, dict):
            refusal = writes.not_an_object(index, object_type)
            results.add_failure(index, "", status_for(refusal), refusal.message)
            continue
        key = str(payload.get("key") or "")
        savepoint = await session.begin_nested()
        try:
            rendered = await save(session, library, access, payload, version)
        except AlteroError as error:
            await savepoint.rollback()
            results.add_failure(
                index, key, status_for(error), error.message, getattr(error, "data", None)
            )
        else:
            if rendered is None:
                # Nothing differs, so nothing is written and the object keeps
                # the version it has. Rolling the savepoint back is what undoes
                # the version the save stamped on it on the way to finding out.
                await savepoint.rollback()
                results.add_unchanged(index, key)
            else:
                await savepoint.commit()
                results.add_successful(index, rendered)

    if results.any_succeeded:
        if kind is not None:
            # Recorded before the commit so it belongs to the same transaction:
            # a write that fails to land records no activity for it.
            changed, trashed = _partition(results)
            if kind is not ActivityKind.ITEMS_CHANGED:
                # Only items carry a trash flag; for anything else every
                # success is a change.
                changed, trashed = changed + trashed, []

            name = (
                groupactivity.name_collections
                if kind is ActivityKind.COLLECTIONS_CHANGED
                else groupactivity.name_items
            )
            await groupactivity.record(
                session,
                library,
                actor_id=actor_id,
                kind=kind,
                count=len(changed),
                objects=await name(session, library, changed),
            )
            await groupactivity.record(
                session,
                library,
                actor_id=actor_id,
                kind=ActivityKind.ITEMS_DELETED,
                count=len(trashed),
                # Named while they are still there: trashed is a flag rather
                # than a removal, so this one could be joined -- but it is read
                # back beside deletions that cannot be, and one of them
                # changing under the reader would be worse than neither.
                objects=await name(session, library, trashed),
            )
        await session.commit()
    else:
        await session.rollback()
        version = previous_version

    return JSONResponse(results.report(), headers=library_headers(version))
