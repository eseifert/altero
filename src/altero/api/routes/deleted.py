"""The delete log."""

from fastapi import APIRouter
from starlette.requests import Request
from starlette.responses import Response

from altero.api.deps import AccessDep, ReadableLibraryDep, SessionDep
from altero.api.responses import object_response
from altero.errors import InvalidInputError
from altero.query import parse_since
from altero.services import deletions

router = APIRouter(tags=["deleted"])


@router.get("/users/{user_id}/deleted")
@router.get("/groups/{group_id}/deleted")
async def list_deleted(
    request: Request,
    session: SessionDep,
    library: ReadableLibraryDep,
    access: AccessDep,
) -> Response:
    """Return everything removed from the library since a given version.

    A client that has been away syncs by asking what changed since the version
    it last saw; without this it could not tell a deletion from an object it
    simply had not fetched.
    """
    # `newer` is API v2's name for it, still read in v3.
    raw = request.query_params.get("since") or request.query_params.get("newer")
    if not raw:
        raise InvalidInputError("'since' parameter must be provided")
    since = parse_since(raw)

    grouped = await deletions.list_deletions(session, library, since, permit=access)
    return object_response(grouped, library.version)
