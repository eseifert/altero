"""Item endpoints.

Turning a page of items into its format is pure Python over data already
loaded, and it can take seconds: fifty items with thousands of creators each,
or an export format that builds XML. It runs in a worker thread, as an export
file's rendering does, so the event loop keeps answering other requests.
"""

import asyncio
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request
from starlette.responses import Response

from altero import atom, cite, serializers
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
from altero.cite import exportitem
from altero.cite import formats as exportformats
from altero.errors import (
    InvalidInputError,
    NotFoundError,
    PreconditionRequiredError,
    RequestTooLargeError,
)
from altero.keys import is_valid_key
from altero.models import ActivityKind, Item, Library
from altero.query import (
    EXPORT_FORMATS,
    ITEM_FORMATS,
    ITEM_SORT_FIELDS,
    SINGLE_OBJECT_FORMATS,
    Format,
    ListQuery,
    parse_list_query,
)
from altero.services import auth, groupactivity, writes
from altero.services import collections as collections_service
from altero.services import items as items_service
from altero.services import itemwrites as item_writes
from altero.services.items import Page, Scope

router = APIRouter(tags=["items"])

#: What an Atom feed says it covers, per scope, in the words the live API uses.
#: ``{name}`` is the collection or the parent item the scope is taken from. The
#: curly quotes are upstream's, character for character, which is why the
#: ambiguous-character rule is waived rather than the punctuation changed.
FEED_DESCRIPTIONS: dict[Scope, str] = {
    Scope.ALL: "Items",
    Scope.TOP: "Top-Level Items",
    Scope.TRASH: "Deleted Items",
    Scope.CHILDREN: "Child Items of ‘{name}’",  # noqa: RUF001
    Scope.COLLECTION: "Items in Collection ‘{name}’",  # noqa: RUF001
    Scope.COLLECTION_TOP: "Top-Level Items in Collection ‘{name}’",  # noqa: RUF001
    # My Publications is a view of the library, and upstream titles its feed
    # exactly as it titles the library's own.
    Scope.PUBLICATIONS: "Items",
    Scope.PUBLICATIONS_TOP: "Top-Level Items",
    Scope.PUBLICATIONS_CHILDREN: "Child Items of ‘{name}’",  # noqa: RUF001
}


async def feed_description(
    session: AsyncSession,
    library: Library,
    scope: Scope,
    key: str | None,
    permit: auth.Access | None = None,
) -> str:
    """Return what an Atom feed of ``scope`` says it covers.

    The collection or parent item is fetched only when the title names one, so
    a JSON listing never pays for it.
    """
    template = FEED_DESCRIPTIONS[scope]
    if "{name}" not in template or key is None:
        return template

    if scope in (Scope.CHILDREN, Scope.PUBLICATIONS_CHILDREN):
        parent = await items_service.get_item(session, library, key, permit=permit)
        name = parent.field_values().get("title", "")
    else:
        name = (await collections_service.get_collection(session, library, key, permit=permit)).name
    return template.format(name=name)


def item_query(
    request: Request, formats: frozenset[Format] = ITEM_FORMATS, *, listing: bool = True
) -> ListQuery:
    return parse_list_query(
        query_params(request),
        sort_fields=ITEM_SORT_FIELDS,
        formats=formats,
        listing=listing,
        key_list_sort="itemKeyList",
    )


async def _with_included(
    envelopes: list[dict[str, Any]],
    items: Sequence[Item],
    library: Library,
    base_url: str,
    query: ListQuery,
    tags: dict[int, list[tuple[str, int]]],
    *,
    published: bool = False,
) -> list[dict[str, Any]]:
    """Apply ``include`` to a page of serialized items.

    ``data`` is one of several things that may be asked for rather than the
    thing itself, so a request naming only ``bib`` gets an envelope with no
    ``data`` in it. Each rendered form is produced per item, because that is
    what a client asking for ``include=bib`` on a listing wants: one
    bibliography entry beside each item, not one document for the page.
    """
    if query.include == frozenset({"data"}):
        return envelopes

    csl = (
        await asyncio.to_thread(cite.csl_items, list(items), library)
        if query.include & {"bib", "citation", "csljson"}
        else []
    )
    rendered: list[tuple[str | None, str | None]] = []
    if query.include & {"bib", "citation"}:
        rendered = await cite.render_entries(
            csl,
            bib="bib" in query.include,
            cite="citation" in query.include,
            style=query.style,
            locale=query.locale,
            linkwrap=query.linkwrap,
        )

    def assemble() -> list[dict[str, Any]]:
        for index, (envelope, item) in enumerate(zip(envelopes, items, strict=True)):
            data = envelope.pop("data")
            bib, citation = rendered[index] if rendered else (None, None)
            view = None
            # In name order, as upstream sorts what was asked for: a set has no
            # order of its own, and its order differs from process to process.
            for name in sorted(query.include):
                if name == "data":
                    envelope["data"] = data
                elif name == "csljson":
                    envelope["csljson"] = csl[index]
                elif name == "citation":
                    envelope["citation"] = citation
                elif name == "bib":
                    envelope["bib"] = bib
                elif name in EXPORT_FORMATS:
                    # One item on its own, in each format asked for: a document
                    # per entry rather than a file, which is what `include` means.
                    view = view or exportitem.export_item(
                        item, library, base_url, tags.get(item.id, []), published=published
                    )
                    envelope[name] = exportformats.render(Format(name), [view])
        return envelopes

    return await asyncio.to_thread(assemble)


async def render_items(
    session: AsyncSession,
    items: Sequence[Item],
    library: Library,
    base_url: str,
    query: ListQuery | None = None,
    *,
    permit: auth.Access | None = None,
    published: bool = False,
) -> list[dict[str, Any]]:
    """Serialize items, gathering the related data their envelopes need.

    The related data is fetched once for the whole page rather than once per
    item: a page of a hundred items would otherwise cost hundreds of round
    trips, which is invisible against a local SQLite file and dominates the
    response against a networked database.

    ``permit`` reaches only ``numChildren``. Everything else here is about the
    items already chosen, and choosing them is the query's business.
    """
    tags = await items_service.tags_for(session, items)
    collections = await items_service.collection_keys_for(session, items, permit=permit)
    children = await items_service.count_children(
        session, items, permit=permit, published=published
    )
    parent_keys = await items_service.parent_keys_for(session, items)
    authors = await items_service.authors_for(session, items)
    # Asked only for a client old enough to need it, which costs a current one
    # nothing.
    newer = (
        await items_service.newer_annotations(session, items)
        if 0 < serializers.SCHEMA_VERSION.get() < serializers.ANNOTATIONS_UNKNOWN_BEFORE
        else set()
    )

    envelopes = await asyncio.to_thread(
        lambda: [
            serializers.item(
                item,
                library,
                base_url,
                tags=tags.get(item.id, []),
                collections=collections.get(item.id, []),
                num_children=children.get(item.id, 0),
                parent_key=parent_keys.get(item.parent_id) if item.parent_id else None,
                authors=authors,
                published=published,
                unknown_to_client=item.id in newer,
            )
            for item in items
        ]
    )
    if query is None:
        return envelopes
    return await _with_included(
        envelopes, items, library, base_url, query, tags, published=published
    )


async def render_item(
    session: AsyncSession,
    item: Item,
    library: Library,
    base_url: str,
    query: ListQuery | None = None,
    *,
    permit: auth.Access | None = None,
    published: bool = False,
) -> dict[str, Any]:
    """Serialize one item."""
    (rendered,) = await render_items(
        session, [item], library, base_url, query, permit=permit, published=published
    )
    return rendered


async def render_page(
    request: Request,
    session: AsyncSession,
    page: Page[Item],
    library: Library,
    base_url: str,
    query: ListQuery,
    describes: str = "Items",
    *,
    permit: auth.Access | None = None,
    published: bool = False,
) -> Response:
    """Render a page of items in the requested format."""
    objects: list[Any] = []
    csljson: list[Any] | None = None
    bibliography: str | None = None
    exported: str | None = None
    feed: AtomFeed | None = None

    if query.response_format is Format.JSON:
        objects = await render_items(
            session, page.objects, library, base_url, query, permit=permit, published=published
        )
    elif query.response_format is Format.ATOM:
        # The same envelopes JSON is built from, so an item has one definition
        # whichever format asked for it.
        envelopes = await render_items(
            session, page.objects, library, base_url, query, permit=permit, published=published
        )
        feed = AtomFeed(
            describes=describes,
            author=atom.author_for(library, base_url),
            entries=await asyncio.to_thread(
                lambda: tuple(atom.item_entry(envelope, query.content) for envelope in envelopes)
            ),
            empty_updated=serializers.timestamp(datetime.now(UTC).replace(tzinfo=None)),
        )
    elif query.response_format is Format.CSLJSON:
        csljson = await asyncio.to_thread(cite.csl_items, page.objects, library)
    elif query.response_format is Format.BIB:
        bibliography = await cite.render_bibliography(
            await asyncio.to_thread(cite.csl_items, page.objects, library),
            style=query.style,
            locale=query.locale,
            linkwrap=query.linkwrap,
        )
    elif query.response_format in EXPORT_FORMATS:
        exported = await export_items(
            session,
            list(page.objects),
            library,
            base_url,
            query.response_format,
            published=published,
        )

    return listing_response(
        request,
        query,
        version=page.library_version,
        total=page.total,
        objects=objects,
        keys=[item.key for item in page.objects],
        versions={item.key: item.version for item in page.objects},
        csljson=csljson,
        bibliography=bibliography,
        exported=exported,
        feed=feed,
    )


async def export_items(
    session: AsyncSession,
    items: Sequence[Item],
    library: Library,
    base_url: str,
    response_format: Format,
    *,
    published: bool = False,
) -> str:
    """Write items in one of the export formats.

    Tags are fetched separately because they belong to the item rather than to
    any of the fields on it -- and a library exported without its tags has lost
    something the person put there, whether the format calls them keywords or
    subjects or writes them into a column of their own.
    """
    stored = await items_service.tags_for(session, items)
    return await asyncio.to_thread(
        lambda: exportformats.render(
            response_format,
            exportitem.export_items(list(items), library, base_url, stored, published=published),
        )
    )


#: Formats that need nothing of an item but its key and version.
KEY_FORMATS = frozenset({Format.KEYS, Format.VERSIONS})


async def render_key_listing(
    request: Request,
    session: AsyncSession,
    library: Library,
    query: ListQuery,
    scope: Scope,
    key: str | None = None,
    *,
    permit: auth.Access | None = None,
) -> Response:
    """Answer ``format=keys`` or ``format=versions`` without loading any item."""
    page = await items_service.list_item_versions(
        session, library, query, scope, key, permit=permit
    )
    return listing_response(
        request,
        query,
        version=page.library_version,
        total=page.total,
        objects=[],
        keys=[item_key for item_key, _ in page.objects],
        versions=dict(page.objects),
    )


async def render_listing(
    request: Request,
    session: AsyncSession,
    library: Library,
    base_url: str,
    scope: Scope,
    key: str | None = None,
    *,
    permit: auth.Access | None = None,
) -> Response:
    query = item_query(request)
    if (response := not_modified(request, library.version)) is not None:
        return response
    if query.response_format in KEY_FORMATS:
        return await render_key_listing(request, session, library, query, scope, key, permit=permit)

    describes = (
        await feed_description(session, library, scope, key, permit)
        if query.response_format is Format.ATOM
        else ""
    )
    page = await items_service.list_items(session, library, query, scope, key, permit=permit)
    return await render_page(
        request,
        session,
        page,
        library,
        base_url,
        query,
        describes,
        permit=permit,
        published=scope in items_service.PUBLISHED_SCOPES,
    )


@router.get("/users/{user_id}/items")
@router.get("/groups/{group_id}/items")
async def list_items(
    request: Request,
    session: SessionDep,
    library: ReadableLibraryDep,
    access: AccessDep,
    base_url: BaseUrlDep,
) -> Response:
    return await render_listing(request, session, library, base_url, Scope.ALL, permit=access)


@router.get("/users/{user_id}/items/top")
@router.get("/groups/{group_id}/items/top")
async def list_top_items(
    request: Request,
    session: SessionDep,
    library: ReadableLibraryDep,
    access: AccessDep,
    base_url: BaseUrlDep,
) -> Response:
    return await render_listing(request, session, library, base_url, Scope.TOP, permit=access)


@router.get("/users/{user_id}/items/trash")
@router.get("/groups/{group_id}/items/trash")
async def list_trashed_items(
    request: Request,
    session: SessionDep,
    library: ReadableLibraryDep,
    access: AccessDep,
    base_url: BaseUrlDep,
) -> Response:
    return await render_listing(request, session, library, base_url, Scope.TRASH, permit=access)


@router.get("/users/{user_id}/items/{item_key}")
@router.get("/groups/{group_id}/items/{item_key}")
async def get_item(
    item_key: str,
    request: Request,
    session: SessionDep,
    library: ReadableLibraryDep,
    access: AccessDep,
    base_url: BaseUrlDep,
) -> Response:
    query = item_query(request, SINGLE_OBJECT_FORMATS, listing=False)
    if (response := not_modified(request, library.version)) is not None:
        return response

    item = await items_service.get_item(session, library, item_key, permit=access)
    return await item_response(session, item, library, base_url, query, permit=access)


async def item_response(
    session: AsyncSession,
    item: Item,
    library: Library,
    base_url: str,
    query: ListQuery,
    *,
    permit: auth.Access | None = None,
    published: bool = False,
) -> Response:
    """Answer a request for one item in the format it asked for."""
    if query.response_format is Format.ATOM:
        envelope = await render_item(
            session, item, library, base_url, query, permit=permit, published=published
        )
        return entry_response(
            atom.item_entry(envelope, query.content),
            atom.author_for(library, base_url),
            item.version,
        )

    if query.response_format is Format.CSLJSON:
        (payload,) = await asyncio.to_thread(cite.csl_items, [item], library)
    elif query.response_format is Format.BIB:
        payload = await cite.render_bibliography(
            await asyncio.to_thread(cite.csl_items, [item], library),
            style=query.style,
            locale=query.locale,
            linkwrap=query.linkwrap,
        )
    elif query.response_format in EXPORT_FORMATS:
        payload = await export_items(
            session, [item], library, base_url, query.response_format, published=published
        )
    else:
        payload = await render_item(
            session, item, library, base_url, query, permit=permit, published=published
        )

    # The item's own version, which upstream reports for one object.
    return object_response(payload, item.version, query.response_format)


@router.get("/users/{user_id}/items/{item_key}/children")
@router.get("/groups/{group_id}/items/{item_key}/children")
async def list_item_children(
    item_key: str,
    request: Request,
    session: SessionDep,
    library: ReadableLibraryDep,
    access: AccessDep,
    base_url: BaseUrlDep,
) -> Response:
    return await render_listing(
        request, session, library, base_url, Scope.CHILDREN, item_key, permit=access
    )


@router.post("/users/{user_id}/items")
@router.post("/groups/{group_id}/items")
async def create_items(
    request: Request,
    session: SessionDep,
    library: WritableLibraryDep,
    access: AccessDep,
    base_url: BaseUrlDep,
    api_key: ApiKeyDep,
) -> Response:
    """Create or update a batch of items.

    Each object is a diff against what is stored -- ``$partialUpdate = true``
    for the whole batch in ``updateMultipleFromJSON`` -- so an object naming an
    item that exists sets what it carries and leaves out what it does not. The
    client uploads exactly that: it keeps the last synced copy and sends only
    the difference, which for a change of item type is
    ``{key, version, itemType}`` and nothing else. Read as a replacement, that
    emptied the item.

    A new item is still a new item and must carry its type; ``save_item``
    reads an object as partial only when it names one that exists.

    Without ``If-Unmodified-Since-Version``, an object naming a key must carry
    its own ``version``, whether or not the item exists; upstream's
    ``checkJSONObjectVersion`` refuses it alone with 428 otherwise.
    """
    unversioned = request.headers.get("If-Unmodified-Since-Version") is None

    async def save(
        session: AsyncSession, library: Library, payload: dict[str, Any], version: int
    ) -> dict[str, Any] | None:
        item = await item_writes.save_item(
            session,
            library,
            payload,
            version,
            detect_unchanged=True,
            restates_date=_restates_dates(request),
            replace=False,
            require_version=unversioned,
            actor_id=api_key.user_id if api_key else None,
            permit=access,
        )
        if item is None:
            return None
        await session.flush()
        return await render_item(session, item, library, base_url, permit=access)

    return await batch_write(
        request,
        session,
        library,
        save,
        object_type="item",
        kind=ActivityKind.ITEMS_CHANGED,
        actor_id=api_key.user_id if api_key else None,
    )


@router.put("/users/{user_id}/items/{item_key}")
@router.put("/groups/{group_id}/items/{item_key}")
async def replace_item(
    item_key: str,
    request: Request,
    session: SessionDep,
    library: WritableLibraryDep,
    access: AccessDep,
    api_key: ApiKeyDep,
) -> Response:
    """Replace an item outright. Properties left out are cleared."""
    return await _write_single(item_key, request, session, library, api_key, access, replace=True)


@router.patch("/users/{user_id}/items/{item_key}")
@router.patch("/groups/{group_id}/items/{item_key}")
async def update_item(
    item_key: str,
    request: Request,
    session: SessionDep,
    library: WritableLibraryDep,
    access: AccessDep,
    api_key: ApiKeyDep,
) -> Response:
    """Update an item in place. Properties left out are untouched."""
    return await _write_single(item_key, request, session, library, api_key, access, replace=False)


def _restates_dates(request: Request) -> bool:
    """Whether this client means the ``dateModified`` it sends with an edit.

    Zotero's do, and leave it as it was for a change that is no edit. Any other
    reads an item, changes a field and sends the whole of it back, date
    included, which kept the old date on the edited item. Told apart by the
    ``User-Agent``, as upstream does it.
    """
    agent = request.headers.get("User-Agent", "")
    return "Zotero" in agent or "Firefox" in agent


async def _write_single(
    item_key: str,
    request: Request,
    session: AsyncSession,
    library: Library,
    api_key: auth.Credential | None,
    access: auth.Access,
    *,
    replace: bool,
) -> Response:
    # Upstream answers an invalid key with 404 before reading anything else;
    # creating an object under one would otherwise fail on the key itself.
    if not is_valid_key(item_key):
        raise NotFoundError("Item does not exist")

    payload = await read_json(request)
    if not isinstance(payload, dict):
        raise InvalidInputError("Uploaded data must be a JSON object")

    header_version = writes.parse_version_header(request.headers.get("If-Unmodified-Since-Version"))
    payload = writes.with_stated_version(writes.editable(payload), header_version)
    writes.check_stated_key(payload, item_key, "item")

    library = await writes.lock_library(session, library)
    await writes.check_missing_object(
        session,
        library,
        Item,
        item_key,
        payload.get("version"),
        patch=not replace,
        object_type="item",
    )
    previous = library.version
    version = await writes.bump_library_version(session, library)
    saved = await item_writes.save_item(
        session,
        library,
        payload,
        version,
        key=item_key,
        replace=replace,
        require_version=True,
        actor_id=api_key.user_id if api_key else None,
        permit=access,
        detect_unchanged=True,
        restates_date=_restates_dates(request),
    )
    return await finish_write(session, saved is not None, previous, version)


@router.delete("/users/{user_id}/items/{item_key}")
@router.delete("/groups/{group_id}/items/{item_key}")
async def delete_item(
    item_key: str,
    request: Request,
    session: SessionDep,
    library: WritableLibraryDep,
    access: AccessDep,
    api_key: ApiKeyDep,
) -> Response:
    """Remove one item. Requires the version the client last saw."""
    library = await writes.lock_library(session, library)
    expected = writes.parse_version_header(request.headers.get("If-Unmodified-Since-Version"))
    if expected is None:
        raise PreconditionRequiredError(
            "If-Unmodified-Since-Version must be provided for delete requests"
        )

    item_row = await items_service.get_item(
        session, library, item_key, related=False, permit=access
    )
    # The object's own version, as upstream compares for a single object:
    # the library having moved on since says nothing about this one.
    writes.check_object_version(item_row.version, expected)
    version = await writes.bump_library_version(session, library)
    # Named first: after the delete there is nothing left to read a name from,
    # and an entry saying only that something was deleted is the one the log
    # exists to improve on.
    named = await groupactivity.name_items(session, library, [item_key])
    await item_writes.delete_items(session, library, [item_key], version, permit=access)
    await groupactivity.record(
        session,
        library,
        actor_id=api_key.user_id if api_key else None,
        kind=ActivityKind.ITEMS_DELETED,
        count=1,
        objects=named,
    )
    await session.commit()

    return Response(status_code=204, headers=library_headers(version))


@router.delete("/users/{user_id}/items")
@router.delete("/groups/{group_id}/items")
async def delete_items(
    request: Request,
    session: SessionDep,
    library: WritableLibraryDep,
    access: AccessDep,
    api_key: ApiKeyDep,
) -> Response:
    """Remove up to fifty items named by the ``itemKey`` parameter."""
    library = await writes.lock_library(session, library)
    expected = writes.parse_version_header(request.headers.get("If-Unmodified-Since-Version"))
    # Checked if sent, as upstream does for several objects; one object's
    # delete, and a tag's, must send it.
    writes.check_library_version(library, expected, required=False)

    keys = [key for key in (request.query_params.get("itemKey") or "").split(",") if key]
    if not keys:
        raise InvalidInputError("'itemKey' parameter not provided")
    if len(keys) > writes.MAX_OBJECTS:
        raise RequestTooLargeError(f"Cannot delete more than {writes.MAX_OBJECTS} items at a time")

    previous = library.version
    version = await writes.bump_library_version(session, library)
    named = await groupactivity.name_items(session, library, keys)
    removed = await item_writes.delete_items(session, library, keys, version, permit=access)
    await groupactivity.record(
        session,
        library,
        actor_id=api_key.user_id if api_key else None,
        kind=ActivityKind.ITEMS_DELETED,
        count=len(keys),
        objects=named,
    )
    # Keys that name nothing delete nothing, and take no version for it.
    return await finish_write(session, removed, previous, version)
