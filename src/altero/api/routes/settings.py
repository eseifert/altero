"""Library settings.

The client keeps tag colours, feeds and similar preferences here, and syncs them
alongside items, so a library is not fully in step without them.
"""

from typing import Any

from fastapi import APIRouter
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from altero.api.deps import AccessDep, ReadableLibraryDep, SessionDep, WritableLibraryDep
from altero.api.jsonbody import read_json
from altero.api.responses import finish_write, library_headers, not_modified
from altero.errors import ForbiddenError, InvalidInputError, RequestTooLargeError
from altero.models import Library
from altero.query import clamp_version
from altero.services import settings as settings_service
from altero.services import writes
from altero.services.auth import Access

router = APIRouter(tags=["settings"])

#: How many settings one write may carry, as upstream's ``$maxWriteSettings``.
#: Each is a statement or more, and the library stays locked until the last.
MAX_WRITE_SETTINGS = 270


@router.get("/users/{user_id}/settings")
@router.get("/groups/{group_id}/settings")
async def list_settings(
    request: Request, session: SessionDep, library: ReadableLibraryDep, access: AccessDep
) -> Response:
    """Return every setting, keyed by name."""
    if (response := not_modified(request, library.version)) is not None:
        return response

    raw = request.query_params.get("since")
    try:
        since = clamp_version(int(raw)) if raw else 0
    except ValueError:
        raise InvalidInputError(f"Invalid 'since' value '{raw}'") from None
    stored = await settings_service.list_settings(session, library, since, permit=access)

    return JSONResponse(
        settings_service.render_all(stored), headers=library_headers(library.version)
    )


@router.get("/users/{user_id}/settings/{name}")
@router.get("/groups/{group_id}/settings/{name}")
async def get_setting(
    name: str, session: SessionDep, library: ReadableLibraryDep, access: AccessDep
) -> Response:
    """Return one setting."""
    setting = await settings_service.get_setting(session, library, name, permit=access)
    # The setting's own version, which upstream reports for one object.
    return JSONResponse(settings_service.render(setting), headers=library_headers(setting.version))


@router.post("/users/{user_id}/settings")
@router.post("/groups/{group_id}/settings")
async def replace_settings(
    request: Request, session: SessionDep, library: WritableLibraryDep, access: AccessDep
) -> Response:
    """Store a batch of settings, given as an object keyed by name."""
    payload = await read_json(request)
    if not isinstance(payload, dict):
        raise InvalidInputError("Uploaded data must be a JSON object")

    library = await writes.lock_library(session, library)
    expected = writes.parse_version_header(request.headers.get("If-Unmodified-Since-Version"))
    writes.check_library_version(library, expected, required=False)

    # As upstream answers a batch naming one of them: those fail, in a write
    # report, and the rest are saved as if they had been sent alone.
    refused = await settings_service.withheld(session, library, access.user_id, payload)
    # Counting what is left, as upstream counts after setting those aside.
    if len(payload) - len(refused) > MAX_WRITE_SETTINGS:
        raise RequestTooLargeError(f"Cannot add more than {MAX_WRITE_SETTINGS} settings at a time")

    previous = library.version
    version = await writes.bump_library_version(session, library)
    changed = False
    for name, value in payload.items():
        if name in refused:
            continue
        saved = await settings_service.save_setting(
            session, library, name, value, version, permit=access
        )
        changed = changed or saved is not None
    finished = await finish_write(session, changed, previous, version)
    if not refused:
        return finished
    failed = {
        str(index): {"key": name, "code": 403, "message": _admin_only(name)}
        for index, name in enumerate(payload)
        if name in refused
    }
    return JSONResponse(
        {"successful": {}, "success": {}, "unchanged": {}, "failed": failed},
        headers=library_headers(version if changed else previous),
    )


def _admin_only(name: str) -> str:
    return f"Only group admins can change setting '{name}'"


async def _refuse_admin_only(
    session: AsyncSession, library: Library, access: Access, names: list[str]
) -> None:
    if refused := await settings_service.withheld(session, library, access.user_id, names):
        raise ForbiddenError(_admin_only(refused[0]))


@router.put("/users/{user_id}/settings/{name}")
@router.put("/groups/{group_id}/settings/{name}")
async def replace_setting(
    name: str, request: Request, session: SessionDep, library: WritableLibraryDep, access: AccessDep
) -> Response:
    """Store one setting."""
    payload: Any = await read_json(request)

    library = await writes.lock_library(session, library)
    await _refuse_admin_only(session, library, access, [name])
    header_version = writes.parse_version_header(request.headers.get("If-Unmodified-Since-Version"))
    if isinstance(payload, dict) and header_version is not None:
        payload = {"version": header_version, **payload}

    previous = library.version
    version = await writes.bump_library_version(session, library)
    saved = await settings_service.save_setting(
        session, library, name, payload, version, permit=access, single=True
    )
    return await finish_write(session, saved is not None, previous, version)


@router.delete("/users/{user_id}/settings/{name}")
@router.delete("/groups/{group_id}/settings/{name}")
async def delete_setting(
    name: str, request: Request, session: SessionDep, library: WritableLibraryDep, access: AccessDep
) -> Response:
    """Remove one setting."""
    library = await writes.lock_library(session, library)
    # ``permit`` reaches this lookup for the reason it reaches the tag rename's:
    # a confined credential sees no settings at all, so every name must answer
    # 404 rather than 404 for an absent one and 403 for a stored one. Asked
    # before the version, as upstream asks it.
    await settings_service.get_setting(session, library, name, permit=access)
    expected = writes.parse_version_header(request.headers.get("If-Unmodified-Since-Version"))
    writes.check_library_version(library, expected, required=True)
    await _refuse_admin_only(session, library, access, [name])
    version = await writes.bump_library_version(session, library)
    await settings_service.delete_settings(session, library, [name], version, permit=access)
    await session.commit()

    return Response(status_code=204, headers=library_headers(version))


@router.delete("/users/{user_id}/settings")
@router.delete("/groups/{group_id}/settings")
async def delete_settings(
    request: Request, session: SessionDep, library: WritableLibraryDep, access: AccessDep
) -> Response:
    """Remove up to fifty settings named by ``settingKey``."""
    library = await writes.lock_library(session, library)
    expected = writes.parse_version_header(request.headers.get("If-Unmodified-Since-Version"))
    writes.check_library_version(library, expected, required=True)

    names = [n for n in (request.query_params.get("settingKey") or "").split(",") if n]
    if not names:
        raise InvalidInputError("settingKey parameter not provided")
    if len(names) > writes.MAX_OBJECTS:
        raise RequestTooLargeError(
            f"Cannot delete more than {writes.MAX_OBJECTS} settings at a time"
        )
    await _refuse_admin_only(session, library, access, names)

    previous = library.version
    version = await writes.bump_library_version(session, library)
    removed = await settings_service.delete_settings(
        session, library, names, version, permit=access
    )
    # Names that no setting has delete nothing, and take no version for it.
    return await finish_write(session, removed, previous, version)
