"""Collection endpoints."""

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request
from starlette.responses import Response

from altero import atom, serializers
from altero.api.batch import batch_write
from altero.api.deps import (
    AccessDep,
    ApiKeyDep,
    BaseUrlDep,
    ReadableLibraryDep,
    SessionDep,
    WritableLibraryDep,
    query_params,
)
from altero.api.jsonbody import read_json
from altero.api.responses import (
    AtomFeed,
    entry_response,
    finish_write,
    library_headers,
    listing_response,
    not_modified,
    object_response,
)
from altero.api.routes.items import (
    FEED_DESCRIPTIONS,
    KEY_FORMATS,
    render_key_listing,
    render_page,
)
from altero.errors import (
    InvalidInputError,
    NotFoundError,
    PreconditionRequiredError,
    RequestTooLargeError,
)
from altero.keys import is_valid_key
from altero.models import ActivityKind, Collection, Library
from altero.query import (
    NAMED_SORT_FIELDS,
    OBJECT_FORMATS,
    SINGLE_NAMED_FORMATS,
    Format,
    ListQuery,
    parse_list_query,
)
from altero.services import auth, writes
from altero.services import collections as collections_service
from altero.services import items as items_service
from altero.services import objectwrites as object_writes
from altero.services.collections import Page
from altero.services.items import Scope

router = APIRouter(tags=["collections"])


def collection_query(
    request: Request, formats: frozenset[Format] = OBJECT_FORMATS, *, listing: bool = True
) -> ListQuery:
    return parse_list_query(
        query_params(request),
        sort_fields=NAMED_SORT_FIELDS,
        formats=formats,
        listing=listing,
        key_list_sort="collectionKeyList",
    )


async def render_collections(
    session: AsyncSession,
    collections: Sequence[Collection],
    library: Library,
    base_url: str,
    *,
    permit: auth.Access | None = None,
) -> list[dict[str, Any]]:
    """Serialize collections, gathering the counts their envelopes report.

    Fetched once for the whole page rather than once per collection, for the
    reason given in :func:`altero.api.routes.items.render_items`.

    ``permit`` reaches only the parent: a collection granted on its own, below
    one that was not, is a top-level collection to that credential, as
    ``/collections/top`` already has it, and names no parent it cannot fetch.
    """
    subcollections = await collections_service.count_subcollections(session, collections)
    items = await collections_service.count_items(session, collections)
    parent_keys = await collections_service.parent_keys_for(session, collections)
    if permit is not None and permit.collections is not None:
        parent_keys = {
            parent: key for parent, key in parent_keys.items() if parent in permit.collections
        }

    return [
        serializers.collection(
            collection,
            library,
            base_url,
            num_collections=subcollections.get(collection.id, 0),
            num_items=items.get(collection.id, 0),
            parent_key=parent_keys.get(collection.parent_id) if collection.parent_id else None,
        )
        for collection in collections
    ]


async def render_collection(
    session: AsyncSession,
    collection: Collection,
    library: Library,
    base_url: str,
    *,
    permit: auth.Access | None = None,
) -> dict[str, Any]:
    """Serialize one collection."""
    (rendered,) = await render_collections(session, [collection], library, base_url, permit=permit)
    return rendered


async def _render_page(
    request: Request,
    session: AsyncSession,
    page: Page[Collection],
    library: Library,
    base_url: str,
    query: ListQuery,
    describes: str = "Collections",
    *,
    permit: auth.Access | None = None,
) -> Response:
    objects: list[Any] = []
    feed: AtomFeed | None = None

    if query.response_format is Format.JSON:
        objects = await render_collections(session, page.objects, library, base_url, permit=permit)
    elif query.response_format is Format.ATOM:
        envelopes = await render_collections(
            session, page.objects, library, base_url, permit=permit
        )
        feed = AtomFeed(
            describes=describes,
            author=atom.author_for(library, base_url),
            entries=tuple(
                atom.collection_entry(envelope, query.content, timestamps=_timestamps(collection))
                for envelope, collection in zip(envelopes, page.objects, strict=True)
            ),
            empty_updated=serializers.timestamp(datetime.now(UTC).replace(tzinfo=None)),
        )

    return listing_response(
        request,
        query,
        version=page.library_version,
        total=page.total,
        objects=objects,
        keys=[collection.key for collection in page.objects],
        versions={collection.key: collection.version for collection in page.objects},
        feed=feed,
    )


def _timestamps(obj: Collection) -> tuple[str, str]:
    """Return an object's ``published`` and ``updated``.

    A collection's JSON envelope carries neither -- the API publishes only an
    item's -- so an Atom entry reads them off the stored row.
    """
    return serializers.timestamp(obj.date_added), serializers.timestamp(obj.date_modified)


@router.get("/users/{user_id}/collections")
@router.get("/groups/{group_id}/collections")
async def list_collections(
    request: Request,
    session: SessionDep,
    library: ReadableLibraryDep,
    access: AccessDep,
    base_url: BaseUrlDep,
) -> Response:
    query = collection_query(request)
    if (response := not_modified(request, library.version)) is not None:
        return response

    page = await collections_service.list_collections(session, library, query, permit=access)
    return await _render_page(request, session, page, library, base_url, query, permit=access)


@router.get("/users/{user_id}/collections/top")
@router.get("/groups/{group_id}/collections/top")
async def list_top_collections(
    request: Request,
    session: SessionDep,
    library: ReadableLibraryDep,
    access: AccessDep,
    base_url: BaseUrlDep,
) -> Response:
    query = collection_query(request)
    page = await collections_service.list_collections(
        session, library, query, top_only=True, permit=access
    )
    return await _render_page(request, session, page, library, base_url, query, permit=access)


@router.get("/users/{user_id}/collections/{collection_key}")
@router.get("/groups/{group_id}/collections/{collection_key}")
async def get_collection(
    collection_key: str,
    request: Request,
    session: SessionDep,
    library: ReadableLibraryDep,
    access: AccessDep,
    base_url: BaseUrlDep,
) -> Response:
    query = collection_query(request, SINGLE_NAMED_FORMATS, listing=False)
    if (response := not_modified(request, library.version)) is not None:
        return response

    collection = await collections_service.get_collection(
        session, library, collection_key, permit=access
    )
    envelope = await render_collection(session, collection, library, base_url, permit=access)

    if query.response_format is Format.ATOM:
        return entry_response(
            atom.collection_entry(envelope, query.content, timestamps=_timestamps(collection)),
            atom.author_for(library, base_url),
            collection.version,
        )

    # The collection's own version, which upstream reports for one object.
    return object_response(envelope, collection.version)


@router.get("/users/{user_id}/collections/{collection_key}/collections")
@router.get("/groups/{group_id}/collections/{collection_key}/collections")
async def list_subcollections(
    collection_key: str,
    request: Request,
    session: SessionDep,
    library: ReadableLibraryDep,
    access: AccessDep,
    base_url: BaseUrlDep,
) -> Response:
    query = collection_query(request)
    page = await collections_service.list_collections(
        session, library, query, parent_key=collection_key, permit=access
    )
    describes = ""
    if query.response_format is Format.ATOM:
        parent = await collections_service.get_collection(
            session, library, collection_key, permit=access
        )
        describes = f"Child Collections of ‘{parent.name}’"  # noqa: RUF001
    return await _render_page(
        request, session, page, library, base_url, query, describes, permit=access
    )


async def _collection_feed_title(
    session: AsyncSession,
    library: Library,
    query: ListQuery,
    scope: Scope,
    collection_key: str,
    permit: auth.Access | None = None,
) -> str:
    """Return what a feed of a collection's items says it covers.

    Empty for every other format, so a JSON listing does not pay for the extra
    lookup the title needs.
    """
    if query.response_format is not Format.ATOM:
        return ""
    collection = await collections_service.get_collection(
        session, library, collection_key, permit=permit
    )
    return FEED_DESCRIPTIONS[scope].format(name=collection.name)


@router.get("/users/{user_id}/collections/{collection_key}/items")
@router.get("/groups/{group_id}/collections/{collection_key}/items")
async def list_collection_items(
    collection_key: str,
    request: Request,
    session: SessionDep,
    library: ReadableLibraryDep,
    access: AccessDep,
    base_url: BaseUrlDep,
) -> Response:
    from altero.api.routes.items import item_query

    query = item_query(request)
    if query.response_format in KEY_FORMATS:
        return await render_key_listing(
            request, session, library, query, Scope.COLLECTION, collection_key, permit=access
        )
    page = await items_service.list_items(
        session, library, query, Scope.COLLECTION, collection_key, permit=access
    )
    return await render_page(
        request,
        session,
        page,
        library,
        base_url,
        query,
        await _collection_feed_title(
            session, library, query, Scope.COLLECTION, collection_key, access
        ),
        permit=access,
    )


@router.get("/users/{user_id}/collections/{collection_key}/items/top")
@router.get("/groups/{group_id}/collections/{collection_key}/items/top")
async def list_top_collection_items(
    collection_key: str,
    request: Request,
    session: SessionDep,
    library: ReadableLibraryDep,
    access: AccessDep,
    base_url: BaseUrlDep,
) -> Response:
    from altero.api.routes.items import item_query

    query = item_query(request)
    if query.response_format in KEY_FORMATS:
        return await render_key_listing(
            request, session, library, query, Scope.COLLECTION_TOP, collection_key, permit=access
        )
    page = await items_service.list_items(
        session, library, query, Scope.COLLECTION_TOP, collection_key, permit=access
    )
    return await render_page(
        request,
        session,
        page,
        library,
        base_url,
        query,
        await _collection_feed_title(
            session, library, query, Scope.COLLECTION_TOP, collection_key, access
        ),
        permit=access,
    )


@router.post("/users/{user_id}/collections")
@router.post("/groups/{group_id}/collections")
async def create_collections(
    request: Request,
    session: SessionDep,
    library: WritableLibraryDep,
    access: AccessDep,
    base_url: BaseUrlDep,
    api_key: ApiKeyDep,
) -> Response:
    """Create or update a batch of collections.

    Each object is a *diff* against what is stored, which is what
    ``updateMultipleFromJSON`` means by passing ``$partialUpdate = true`` for
    the whole batch. The desktop client relies on it: with the previous version
    in its ``syncCache`` it uploads only what changed, so a collection sent to
    the trash arrives as ``{key, version, deleted}`` and nothing else. A new
    collection is still a new collection and must carry a name --
    ``save_collection`` reads an object as partial only when it names one that
    exists, which is upstream's ``$partialUpdate && $exists``. A keyed object
    states its version when the request does not, as for items.
    """
    unversioned = request.headers.get("If-Unmodified-Since-Version") is None

    async def save(
        session: AsyncSession, library: Library, payload: dict[str, Any], version: int
    ) -> dict[str, Any] | None:
        collection = await object_writes.save_collection(
            session,
            library,
            payload,
            version,
            detect_unchanged=True,
            replace=False,
            require_version=unversioned,
            permit=access,
        )
        if collection is None:
            return None
        return await render_collection(session, collection, library, base_url, permit=access)

    return await batch_write(
        request,
        session,
        library,
        save,
        object_type="collection",
        kind=ActivityKind.COLLECTIONS_CHANGED,
        actor_id=api_key.user_id if api_key else None,
    )


@router.put("/users/{user_id}/collections/{collection_key}")
@router.put("/groups/{group_id}/collections/{collection_key}")
async def replace_collection(
    collection_key: str,
    request: Request,
    session: SessionDep,
    library: WritableLibraryDep,
    access: AccessDep,
) -> Response:
    """Replace one collection. Properties left out are cleared."""
    return await _write_single(collection_key, request, session, library, access, replace=True)


@router.patch("/users/{user_id}/collections/{collection_key}")
@router.patch("/groups/{group_id}/collections/{collection_key}")
async def update_collection(
    collection_key: str,
    request: Request,
    session: SessionDep,
    library: WritableLibraryDep,
    access: AccessDep,
) -> Response:
    """Update one collection in place. Properties left out are untouched."""
    return await _write_single(collection_key, request, session, library, access, replace=False)


async def _write_single(
    collection_key: str,
    request: Request,
    session: AsyncSession,
    library: Library,
    access: auth.Access,
    *,
    replace: bool,
) -> Response:
    # As for items and saved searches: an invalid key is a 404 before anything
    # else, and a valid one that names nothing is created, as upstream's
    # "create object by PUT" has it.
    if not is_valid_key(collection_key):
        raise NotFoundError("Collection not found")

    payload = await read_json(request)
    if not isinstance(payload, dict):
        raise InvalidInputError("Uploaded data must be a JSON object")

    header_version = writes.parse_version_header(request.headers.get("If-Unmodified-Since-Version"))
    payload = writes.with_stated_version(writes.editable(payload), header_version)
    writes.check_stated_key(payload, collection_key, "collection")

    library = await writes.lock_library(session, library)
    await writes.check_missing_object(
        session,
        library,
        Collection,
        collection_key,
        payload.get("version"),
        patch=not replace,
        object_type="collection",
    )
    previous = library.version
    version = await writes.bump_library_version(session, library)
    saved = await object_writes.save_collection(
        session,
        library,
        payload,
        version,
        key=collection_key,
        replace=replace,
        require_version=True,
        permit=access,
        detect_unchanged=True,
    )
    return await finish_write(session, saved is not None, previous, version)


@router.delete("/users/{user_id}/collections/{collection_key}")
@router.delete("/groups/{group_id}/collections/{collection_key}")
async def delete_collection(
    collection_key: str,
    request: Request,
    session: SessionDep,
    library: WritableLibraryDep,
    access: AccessDep,
) -> Response:
    """Remove one collection. Nested collections move up to its parent."""
    library = await writes.lock_library(session, library)
    expected = writes.parse_version_header(request.headers.get("If-Unmodified-Since-Version"))
    if expected is None:
        raise PreconditionRequiredError(
            "If-Unmodified-Since-Version must be provided for delete requests"
        )

    collection = await collections_service.get_collection(
        session, library, collection_key, permit=access
    )
    # The object's own version, as upstream compares for a single object:
    # the library having moved on since says nothing about this one.
    writes.check_object_version(collection.version, expected, object_type="collection")
    version = await writes.bump_library_version(session, library)
    await object_writes.delete_collections(
        session, library, [collection_key], version, permit=access
    )
    await session.commit()

    return Response(status_code=204, headers=library_headers(version))


@router.delete("/users/{user_id}/collections")
@router.delete("/groups/{group_id}/collections")
async def delete_collections(
    request: Request,
    session: SessionDep,
    library: WritableLibraryDep,
    access: AccessDep,
) -> Response:
    """Remove up to fifty collections named by ``collectionKey``."""
    library = await writes.lock_library(session, library)
    expected = writes.parse_version_header(request.headers.get("If-Unmodified-Since-Version"))
    # Checked if sent, as upstream does for several objects; one object's
    # delete, and a tag's, must send it.
    writes.check_library_version(library, expected, required=False)

    keys = [k for k in (request.query_params.get("collectionKey") or "").split(",") if k]
    if not keys:
        raise InvalidInputError("'collectionKey' parameter not provided")
    if len(keys) > writes.MAX_OBJECTS:
        raise RequestTooLargeError(
            f"Cannot delete more than {writes.MAX_OBJECTS} collections at a time"
        )

    previous = library.version
    version = await writes.bump_library_version(session, library)
    removed = await object_writes.delete_collections(session, library, keys, version, permit=access)
    # Keys that name nothing delete nothing, and take no version for it.
    return await finish_write(session, removed, previous, version)
