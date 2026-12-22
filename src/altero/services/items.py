"""Reading items out of a library."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum, auto
from typing import Any, NamedTuple

from sqlalchemy import ColumnElement, Select, and_, case, distinct, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute, aliased, lazyload
from sqlalchemy.orm.attributes import set_committed_value

from altero.db import CHUNK, UNICODE_LOWER, all_of, chunked, id_list, ilike
from altero.errors import InvalidInputError, NotFoundError
from altero.itemschema import get_schema
from altero.models import (
    Collection,
    CollectionItem,
    FullText,
    Item,
    ItemCreator,
    ItemField,
    ItemTag,
    Library,
    LibraryType,
    Tag,
    User,
)
from altero.models.fulltext import SEARCH_TABLE
from altero.models.fulltext import search_table as fulltext_search
from altero.pagination import UNLIMITED
from altero.query import Direction, ListQuery, QuickSearchMode
from altero.search import SearchExpression, parse_search_string
from altero.services import duplicates
from altero.services.auth import Access

#: Fields consulted by a ``titleCreatorYear`` quick search, via the sort keys
#: that already hold each item type's title, creator and date.
_QUICK_SEARCH_COLUMNS = (Item.sort_title, Item.sort_creator, Item.sort_date)

#: Sort parameters that map straight onto a column of ``items``.
_COLUMN_SORTS = {
    "dateAdded": Item.date_added,
    "dateModified": Item.date_modified,
    "itemType": Item.item_type,
    "title": Item.sort_title,
    "creator": Item.sort_creator,
    "date": Item.sort_date_sql,
    "serverDateModified": Item.server_date_modified,
    # Not a sort a client can name: what My Publications orders by instead of
    # the dates it leaves out. See :func:`_as_published`.
    "version": Item.version,
}

#: Sorts by what a published item is served without: its two dates, and the
#: people behind it, which fall back to ``dateAdded`` in a personal library.
_WITHHELD_SORTS = frozenset(
    {"dateAdded", "dateModified", "serverDateModified", "addedBy", "editedBy"}
)


class Scope(StrEnum):
    """Which slice of a library an item listing covers."""

    ALL = auto()
    TOP = auto()
    TRASH = auto()
    CHILDREN = auto()
    COLLECTION = auto()
    COLLECTION_TOP = auto()
    #: A collection together with everything nested inside it. Not in the v3
    #: API, which scopes to one collection exactly; it is the desktop client's
    #: "Show Items from Subcollections", and here it is what a shared collection
    #: link means -- somebody sharing a branch means the branch.
    COLLECTION_TREE = auto()
    COLLECTION_TREE_TOP = auto()
    #: The owner's My Publications, which is a public view of one library.
    PUBLICATIONS = auto()
    PUBLICATIONS_TOP = auto()
    #: The published children of a published item.
    PUBLICATIONS_CHILDREN = auto()
    #: The three views the desktop client offers beside the collections. None
    #: of them is in the v3 API: the client works each one out in the copy of
    #: the library it holds, so altero has to answer them from the library
    #: itself. See `docs/compatibility.md`.
    UNFILED = auto()
    DUPLICATES = auto()
    RECENTLY_READ = auto()


def paginate[*Row](statement: Select[*Row], query: ListQuery) -> Select[*Row]:
    """Apply ``start`` and ``limit``, omitting LIMIT when the page is unlimited.

    ``format=keys`` and ``format=versions`` default to unlimited, so the whole
    result set comes back in one response.
    """
    statement = statement.offset(query.start) if query.start else statement
    return statement if query.limit == UNLIMITED else statement.limit(query.limit)


async def count_matches(
    session: AsyncSession,
    statement: Select[Any],
    query: ListQuery,
    returned: int,
) -> int:
    """Return how many objects ``statement`` matches, for ``Total-Results``.

    An unlimited page holds every match from ``start`` onwards, so the total is
    already known and counting again would scan the library a second time. That
    is the ``format=keys`` and ``format=versions`` case, which is what a syncing
    client asks for most often.
    """
    if query.limit == UNLIMITED:
        return query.start + returned

    total = await session.scalar(select(func.count()).select_from(statement.subquery()))
    return total or 0


async def counted_page(
    session: AsyncSession,
    statement: Select[*tuple[Any, ...]],
    query: ListQuery,
    order: Callable[[Select[Any]], Select[Any]],
) -> tuple[list[tuple[Any, ...]], int]:
    """Return one page of ``statement``'s rows with the total it matches.

    For a statement whose filter costs more than the page it selects -- a quick
    search over every title, a tag listing that aggregates the library's tags
    -- the total rides on the page as ``count(*) OVER ()``, so the filter is
    evaluated once. A cheap filter is better served by :func:`count_matches`:
    SQLite buffers every matching row to evaluate the window, which made an
    ordinary item listing three times slower.
    """
    if query.limit == UNLIMITED:
        rows = (await session.execute(paginate(order(statement), query))).all()
        return [tuple(row) for row in rows], query.start + len(rows)

    counted = statement.add_columns(func.count().over())
    rows = (await session.execute(paginate(order(counted), query))).all()
    if not rows:
        # A page past the last match has no row to carry the total.
        return [], await count_matches(session, statement, query, 0)
    return [tuple(row)[:-1] for row in rows], rows[0][-1]


@dataclass(frozen=True, slots=True)
class Page[T]:
    """One page of results, with the totals the response headers need."""

    objects: list[T]
    total: int
    library_version: int


def _field_sort(name: str) -> ColumnElement[Any]:
    """Return a sort expression for a field kept in ``item_fields``."""
    return (
        select(ItemField.value)
        .where(ItemField.item_id == Item.id, ItemField.field == name)
        .scalar_subquery()
    )


#: Sorts that order by a person rather than by a value on the item, with the
#: column each reads. ``editedBy`` is not upstream's; see the authorship section
#: of ``docs/compatibility.md``.
_AUTHOR_SORTS: dict[str, InstrumentedAttribute[int | None]] = {
    "addedBy": Item.created_by_user_id,
    "editedBy": Item.last_modified_by_user_id,
}


def _author_name_sort(column: InstrumentedAttribute[int | None]) -> ColumnElement[Any]:
    """Return a sort expression for the name behind ``column``.

    The name is the display name or the username, which is what
    ``Zotero_Users::getName`` returns and therefore what upstream sorts on --
    not the username alone, and not the id.
    """
    return (
        select(func.coalesce(func.nullif(User.display_name, ""), User.username))
        .where(User.id == column)
        .scalar_subquery()
    )


def key_list_order(column: InstrumentedAttribute[str], keys: Sequence[str]) -> ColumnElement[Any]:
    """Return a sort expression placing each key where the request named it.

    MySQL's ``FIELD()``, which upstream sorts by: a key named twice counts where
    it was first named.
    """
    positions: dict[str, int] = {}
    for position, key in enumerate(keys):
        positions.setdefault(key, position)
    if not positions:
        return literal(0)
    return case(positions, value=column)


def _apply_sort(statement: Select[Any], query: ListQuery, *, by_author: bool = True) -> Select[Any]:
    """Order a listing.

    Args:
        by_author: Whether ``addedBy`` and ``editedBy`` have anything to sort
            by. When they do not -- a personal library, or a group whose items
            all predate authorship being recorded -- upstream quietly sorts by
            ``dateAdded`` instead, which is what ``False`` produces.
    """
    author_column = _AUTHOR_SORTS.get(query.sort)
    # Whether the sort reads text that may be missing or empty. Upstream sorts
    # such values after the others ascending and before them descending; only
    # its title and date sorts let an empty value compare as itself.
    may_be_empty = True
    if query.sort == "itemKeyList":
        column = key_list_order(Item.key, query.item_keys)
        may_be_empty = False
    elif author_column is not None:
        column = _author_name_sort(author_column) if by_author else Item.date_added
        may_be_empty = by_author
    elif (mapped := _COLUMN_SORTS.get(query.sort)) is not None:
        column = mapped
        may_be_empty = query.sort == "creator"
    else:
        # Everything else names an ordinary field, e.g. publisher or language.
        column = _field_sort(query.sort)

    descending = query.direction is Direction.DESCENDING
    ordering: list[ColumnElement[Any]] = []
    if may_be_empty:
        empty = func.coalesce(column, "") == ""
        ordering.append(empty.desc() if descending else empty.asc())
    # A date is sorted as upstream stores it, the date it was read as and then
    # the text written.
    if query.sort == "date":
        ordering.append(column.desc() if descending else column.asc())
        column = Item.sort_date
    # The sort alone is not a total order. Upstream breaks ties by version and
    # then by id, in the sort's direction, which also keeps pagination stable.
    for tiebreak in (column, Item.version, Item.id):
        ordering.append(tiebreak.desc() if descending else tiebreak.asc())
    return statement.order_by(*ordering)


async def _has_authorship(session: AsyncSession, library: Library, sort: str) -> bool:
    """Whether anything in ``library`` records the author ``sort`` reads.

    Asked once per request rather than assumed, because upstream's fallback
    depends on the answer: it runs the same check with a `SELECT DISTINCT
    createdByUserID` before deciding what to order by.
    """
    column = _AUTHOR_SORTS.get(sort)
    if column is None:
        return False

    found = await session.scalar(
        select(Item.id).where(Item.library_id == library.id, column.is_not(None)).limit(1)
    )
    return found is not None


def confined_to_collections(collection_ids: frozenset[int]) -> ColumnElement[bool]:
    """Return the predicate that keeps a listing inside ``collection_ids``.

    The whole of what a resource-scoped OAuth grant means for items, in one
    clause. It goes in beside the other filters rather than around the result,
    for the reason ``include_notes`` does: filtering afterwards leaves an item
    outside the grant able to surface a parent inside it, and leaves every
    count, total and ``Last-Modified-Version`` computed over the wrong set.

    Three ways an item is inside:

    - it is filed in one of the collections;
    - its parent is -- a note, an attachment or an annotation is never filed in
      a collection itself, so a grant that reached only filed items would hand
      an application a paper it could not open;
    - its grandparent is, which is an annotation under an attachment under a
      filed item, and is as deep as Zotero nests.

    Nothing else is: an unfiled item is out, an item filed only in a collection
    the grant does not name is out, and a child of one of those is out with it.
    """
    filed = select(CollectionItem.item_id).where(CollectionItem.collection_id.in_(collection_ids))
    child = aliased(Item)
    # The attachments of filed items, so that an annotation under one is reached
    # without a second join on the outer query.
    below = select(child.id).where(child.parent_id.in_(filed))
    return or_(
        Item.id.in_(filed),
        Item.parent_id.in_(filed),
        Item.parent_id.in_(below),
    )


def _confinement_filters(permit: Access | None) -> list[ColumnElement[bool]]:
    """Return the confinement clauses ``permit`` asks for, if any."""
    if permit is None or permit.collections is None:
        return []
    return [confined_to_collections(permit.collections)]


def note_content() -> ColumnElement[bool]:
    """True for what a credential without note access must not see.

    The notes, and the images embedded in them, which are a note's children
    and the only children a note can have. Upstream withholds the notes alone
    (``itemTypeID != 1``), which left a note's images listed under its key and
    downloadable with file access: the note's content, outside the note.
    """
    note = aliased(Item)
    return or_(
        Item.item_type == "note",
        and_(
            Item.parent_id.is_not(None),
            Item.parent_id.in_(select(note.id).where(note.item_type == "note")),
        ),
    )


async def is_note_content(session: AsyncSession, item: Item) -> bool:
    """:func:`note_content` for an item already loaded."""
    if item.item_type == "note":
        return True
    if item.parent_id is None or item.item_type != "attachment":
        return False
    parent = await session.scalar(select(Item.item_type).where(Item.id == item.parent_id))
    return parent == "note"


def _may_read_notes(permit: Access | None) -> bool:
    """Whether ``permit`` may read this library's notes.

    ``None`` means a path with no credential to hold to -- a restore, an
    import, the command line -- and those read everything, exactly as they did
    when this was a bare ``include_notes=True``.
    """
    return permit is None or permit.notes


#: How many ``tag`` parameters are answered by a subquery each. Beyond this the
#: items are looked up first; see :func:`_tag_filters`.
SUBQUERY_TAG_EXPRESSIONS = 8


def _folded(name: Any, dialect: str) -> ColumnElement[str]:
    """A tag name in lower case, in every alphabet on either backend.

    Upstream matches ``tag`` in ``utf8mb4_unicode_ci``, so ``tag=B`` finds an
    item tagged ``b``. That collation also ignores accents, which this does not.
    """
    return getattr(func, UNICODE_LOWER)(name) if dialect == "sqlite" else func.lower(name)


def _carries_any(
    library_id: int, expression: SearchExpression, dialect: str
) -> ColumnElement[bool]:
    """Whether an item carries one of the expression's tags, or none if negated.

    A list of item ids rather than a correlated EXISTS: SQLite runs the EXISTS
    once per item in the library, where the list is one index walk from the
    tag. ``item_id`` is never NULL, so ``NOT IN`` means what ``NOT EXISTS``
    meant. One ``IN`` for all the alternatives, because one clause each nested
    a level per alternative, and SQLite refuses a statement nested a thousand
    deep.
    """
    carriers = (
        select(ItemTag.item_id)
        .join(Tag, Tag.id == ItemTag.tag_id)
        .where(
            Tag.library_id == library_id,
            _folded(Tag.name, dialect).in_(sorted({value.lower() for value in expression.values})),
        )
    )
    return Item.id.not_in(carriers) if expression.negated else Item.id.in_(carriers)


async def _tag_filters(
    session: AsyncSession, library_id: int, expressions: Sequence[SearchExpression]
) -> list[ColumnElement[bool]]:
    """Return the predicates for the ``tag`` parameters, ignoring case.

    A few parameters are a subquery each, which is the cheapest way to page
    through a tag carried by most of a library. Many of them are combined the
    way upstream's ``Zotero_Items::search`` combines all of them: the items
    carrying each tag are looked up first, an alternative adds its items, a
    repeated parameter keeps only the items every one matched, and a negated
    one removes its items. A subquery each made the statement grow with the
    request: SQLite refuses one nested a thousand deep, and PostgreSQL spent
    seconds planning a few hundred before reading a row.
    """
    dialect = session.get_bind().dialect.name
    names = sorted({name.lower() for expression in expressions for name in expression.values})
    if len(expressions) <= SUBQUERY_TAG_EXPRESSIONS and len(names) <= CHUNK:
        return [_carries_any(library_id, expression, dialect) for expression in expressions]

    carriers: dict[str, set[int]] = {}
    for chunk in chunked(names):
        found = await session.execute(
            select(_folded(Tag.name, dialect), ItemTag.item_id)
            .join(ItemTag, ItemTag.tag_id == Tag.id)
            .where(Tag.library_id == library_id, _folded(Tag.name, dialect).in_(chunk))
        )
        for name, item_id in found:
            carriers.setdefault(name, set()).add(item_id)

    wanted: set[int] | None = None
    unwanted: set[int] = set()
    for expression in expressions:
        matched = set().union(*(carriers.get(name.lower(), ()) for name in expression.values))
        if expression.negated:
            unwanted |= matched
        else:
            wanted = matched if wanted is None else wanted & matched

    # An id list, so the statement keeps one shape however many tags there were.
    if wanted is not None:
        return [Item.id.in_(id_list(wanted - unwanted))]
    return [Item.id.not_in(id_list(unwanted))] if unwanted else []


def _item_type_filters(expressions: Sequence[SearchExpression]) -> list[ColumnElement[bool]]:
    """Return one ``IN`` per ``itemType`` expression, however many alternatives it has.

    Alternatives joined by ``OR`` nest a level each, and SQLite refuses a
    statement nested a thousand deep.
    """
    clauses: list[ColumnElement[bool]] = []
    for expression in expressions:
        types = sorted(set(expression.values))
        clauses.append(
            Item.item_type.not_in(types) if expression.negated else Item.item_type.in_(types)
        )
    return clauses


def _quick_search(query: ListQuery, library_id: int, *, dialect: str) -> ColumnElement[bool]:
    """Return the predicate for the ``q`` parameter.

    The query is split into parts, each of which must match something: upstream
    emits one `AND (...)` per part and ORs the fields together inside it, so
    ``q=quantum computing`` wants both words and not the phrase.

    Every part is a substring, ``%part%``, matched without regard to case in
    any alphabet. The full text is matched through the index each backend keeps
    for it -- see ``models/fulltext.py`` -- and everything else by
    :func:`altero.db.ilike`.
    """
    clauses: list[ColumnElement[bool]] = []
    # A word asked for twice is asked for once.
    for part in dict.fromkeys(parse_search_string(query.q or "")):
        pattern = f"%{part}%"
        alternatives: list[ColumnElement[bool]] = [
            ilike(column, pattern, dialect=dialect) for column in _QUICK_SEARCH_COLUMNS
        ]

        if query.qmode == QuickSearchMode.EVERYTHING:
            # Held to the library as well as to the item. Inside an OR,
            # PostgreSQL evaluates these once as a hashed subplan rather than
            # per row, and without the library that subplan reads every field
            # and every full text of the instance: 4.5 s for a library of 200
            # items beside one of 20,000. SQLite looks a field up per row,
            # where the join it needs to reach its library made a large
            # library's search 5% slower -- so it is held only where it helps.
            fields = select(ItemField.item_id).where(
                ItemField.item_id == Item.id, ilike(ItemField.value, pattern, dialect=dialect)
            )
            if dialect == "postgresql":
                owner = aliased(Item)
                fields = fields.join(owner, owner.id == ItemField.item_id).where(
                    owner.library_id == library_id
                )
            alternatives.append(fields.exists())
            if query.full_text:
                alternatives.append(_full_text_matches(part, library_id, dialect=dialect))

        clauses.append(or_(*alternatives))

    # Every part can drop out -- `q=0` is upstream's case -- and a search with
    # nothing left to ask for restricts nothing.
    return all_of(clauses)


def _full_text_matches(part: str, library_id: int, *, dialect: str) -> ColumnElement[bool]:
    """Whether an item's full text holds ``part``, through the backend's index.

    PostgreSQL answers ``ILIKE`` from the trigram GIN index on the library and
    the text. SQLite asks its FTS5 trigram table for the part as a phrase,
    which is the same substring folded across Unicode: a ``LIKE`` there is
    answered from the index as well, but every row it finds is then read
    again and checked -- 0.8 s against 0.05 s for a word in 30,000 texts. A
    part too short for a trigram, or holding ``LIKE``'s own wildcards, which
    a phrase would take literally, is left to the ``LIKE``.
    """
    pattern = f"%{part}%"
    if dialect == "sqlite":
        if len(part) >= 3 and not ("%" in part or "_" in part):
            found = fulltext_search.c[SEARCH_TABLE].match('"' + part.replace('"', '""') + '"')
        else:
            found = ilike(fulltext_search.c.content, pattern, dialect=dialect)
        return Item.id.in_(select(fulltext_search.c.rowid).where(found))
    return (
        select(FullText.item_id)
        .where(
            FullText.item_id == Item.id,
            FullText.library_id == library_id,
            FullText.content.ilike(pattern),
        )
        .exists()
    )


async def _scope_filters(
    session: AsyncSession,
    library: Library,
    scope: Scope,
    key: str | None,
    to_parents: bool,
    permit: Access | None,
) -> list[ColumnElement[bool]]:
    """Return the predicates that restrict a listing to ``scope``.

    ``to_parents`` says the caller will map matches onto their top-level items
    afterwards, so a ``/top`` scope must not exclude child items here: they are
    how their parents are found.
    """
    if scope is Scope.TRASH:
        return [Item.deleted.is_(True)]

    if scope is Scope.TOP:
        return [] if to_parents else [Item.parent_id.is_(None)]

    if scope in PUBLISHED_SCOPES:
        published: list[ColumnElement[bool]] = [Item.in_publications.is_(True)]
        if scope is Scope.PUBLICATIONS_TOP and not to_parents:
            published.append(Item.parent_id.is_(None))
        if scope is Scope.PUBLICATIONS_CHILDREN:
            # A parent that is not published, or is in the trash, is not there.
            parent = await get_item(session, library, key or "", permit=permit, related=False)
            if not parent.in_publications or parent.deleted:
                raise NotFoundError("Item does not exist")
            published.append(Item.parent_id == parent.id)
        return published

    if scope is Scope.CHILDREN:
        # A note the credential cannot see has no children it can see either,
        # and answering an empty list where an unknown key answers 404 would
        # say the note is there.
        parent = await get_item(session, library, key or "", permit=permit, related=False)
        return [Item.parent_id == parent.id]

    if scope is Scope.UNFILED:
        # Filed nowhere: exactly what the client's Unfiled Items shows, and the
        # only one of the three that is a plain question about the rows.
        filed = select(CollectionItem.item_id).where(CollectionItem.item_id == Item.id).exists()
        unfiled: list[ColumnElement[bool]] = [~filed, Item.deleted.is_(False)]
        if not to_parents:
            unfiled.append(Item.parent_id.is_(None))
        return unfiled

    if scope is Scope.DUPLICATES:
        found = await duplicates.duplicate_item_ids(session, library)
        # `in_(())` is a valid empty predicate, so a library with no duplicates
        # answers with an empty page rather than with everything.
        return [Item.id.in_(id_list(found))]

    if scope is Scope.RECENTLY_READ:
        return [Item.id.in_(id_list(await _recently_read_ids(session, library)))]

    if scope in (
        Scope.COLLECTION,
        Scope.COLLECTION_TOP,
        Scope.COLLECTION_TREE,
        Scope.COLLECTION_TREE_TOP,
    ):
        collection = await session.scalar(
            select(Collection).where(Collection.library_id == library.id, Collection.key == key)
        )
        if collection is None:
            raise NotFoundError("Collection not found")
        # A collection outside the grant is *not found* rather than forbidden,
        # the way a withheld note is: a refusal that named it would confirm the
        # collection exists, which is the one thing a listing scoped to somebody
        # else's collection must not do.
        confined = permit.collections if permit is not None else None
        if confined is not None and collection.id not in confined:
            raise NotFoundError("Collection not found")

        recursive = scope in (Scope.COLLECTION_TREE, Scope.COLLECTION_TREE_TOP)
        if recursive:
            from altero.services.collections import subtree

            ids = [entry.id for entry in await subtree(session, collection, include_trashed=False)]
        else:
            ids = [collection.id]

        # A list rather than a correlated EXISTS: SQLite runs the EXISTS once
        # per item in the library, where the list is one index walk.
        member = Item.id.in_(
            select(CollectionItem.item_id).where(CollectionItem.collection_id.in_(ids))
        )
        filters: list[ColumnElement[bool]] = [member]
        if scope in (Scope.COLLECTION_TOP, Scope.COLLECTION_TREE_TOP) and not to_parents:
            filters.append(Item.parent_id.is_(None))
        return filters

    return []


#: How far back "recently" reaches. A guess: the client keeps this view as a
#: saved search whose terms altero cannot see, and a window is the reading of it
#: that cannot quietly grow into "everything ever opened". Recorded as a guess
#: in `docs/compatibility.md`.
RECENTLY_READ_DAYS = 90


async def _recently_read_ids(session: AsyncSession, library: Library) -> set[int]:
    """Return the items whose attachments were read in the last three months.

    Read off `lastRead`, which Zotero 7 writes onto an attachment when its
    reader is closed and syncs like any other field. The item that comes back
    is the one the sidebar lists -- an attachment's parent where it has one,
    and the attachment itself where it is top-level.
    """
    since = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=RECENTLY_READ_DAYS)
    cutoff = since.timestamp()

    rows = await session.execute(
        select(Item.id, Item.parent_id, ItemField.value)
        .join(ItemField, ItemField.item_id == Item.id)
        .where(
            Item.library_id == library.id,
            Item.deleted.is_(False),
            ItemField.field == "lastRead",
        )
    )

    read: set[int] = set()
    for item_id, parent_id, value in rows.all():
        try:
            # Seconds since the epoch, as the client writes it. Anything else
            # is a field altero did not write and does not have to understand.
            when = float(value)
        except TypeError, ValueError:
            continue
        if when >= cutoff:
            read.add(parent_id or item_id)
    return read


#: The views of My Publications, which show only what is published.
PUBLISHED_SCOPES = frozenset(
    {Scope.PUBLICATIONS, Scope.PUBLICATIONS_TOP, Scope.PUBLICATIONS_CHILDREN}
)

#: Scopes that answer with top-level items, and so have parents to map onto.
_TOP_SCOPES = frozenset(
    {
        Scope.TOP,
        Scope.COLLECTION_TOP,
        Scope.COLLECTION_TREE_TOP,
        Scope.PUBLICATIONS_TOP,
        Scope.UNFILED,
        Scope.DUPLICATES,
        Scope.RECENTLY_READ,
    }
)


def _as_published(query: ListQuery, scope: Scope) -> ListQuery:
    """Return ``query`` as My Publications answers it.

    A published item is served without its tags and dates, as upstream serves
    it. Upstream still filters by those tags and orders by those dates, which
    tells anybody which published item carries a private tag and in what order
    the owner added things. Here the tags are ignored, as ``includeTrashed`` is,
    and a date order becomes the order of the versions every item shows.
    """
    if scope not in PUBLISHED_SCOPES:
        return query
    sort = "version" if query.sort in _WITHHELD_SORTS else query.sort
    return replace(query, tags=(), sort=sort)


def _matches_child_items(query: ListQuery) -> bool:
    """Whether ``query`` can be satisfied by a child item.

    These are the four parameters upstream keeps its parent-items table for. A
    quick search reaches an attachment's full text and a child note's title, a
    tag or a key may name a child, and `itemType=annotation` asks for children
    only -- so in a ``/top`` listing each of them describes a parent indirectly.

    `since` is deliberately absent, as it is upstream: it is what a syncing
    client sends, and answering it with parents would report objects whose own
    version had not moved.
    """
    return bool(query.q or query.tags or query.item_keys or query.item_types)


async def build_item_query(
    session: AsyncSession,
    library: Library,
    query: ListQuery,
    scope: Scope = Scope.ALL,
    key: str | None = None,
    *,
    permit: Access | None = None,
) -> Select[Any]:
    """Return the ``SELECT`` matching ``query`` within ``scope``, unordered.

    Args:
        permit: What the caller may read, or ``None`` for a path with no
            credential to hold to -- a restore, an import, the command line.
            Two things are read off it and both narrow the same statement:

            ``notes`` is whether the caller may read this library's notes. A
            credential can withhold that -- an API key's ``notes`` permission,
            an OAuth token's ``notes.read`` scope -- and what it withholds is
            the note itself rather than the text on it: upstream's
            ``itemTypeID != 1`` clause in ``Zotero_Items::search``.

            ``collections`` is the resource-scoped OAuth grant, and is
            :func:`confined_to_collections`.

            Both filters go in beside the others rather than around the result,
            so nothing outside can surface a parent it matched, and every count,
            total and page boundary is computed over what the caller may see.
    """
    query = _as_published(query, scope)
    to_parents = scope in _TOP_SCOPES and _matches_child_items(query)
    # My Publications never shows the trash, whatever was asked for: upstream
    # turns `includeTrashed` off for every publications request.
    published = scope in PUBLISHED_SCOPES
    include_trashed = query.include_trashed and not published

    filters: list[ColumnElement[bool]] = [Item.library_id == library.id]
    filters += await _scope_filters(session, library, scope, key, to_parents, permit)
    filters += _confinement_filters(permit)

    if not _may_read_notes(permit):
        filters.append(~note_content())

    # The trash is excluded everywhere except in the trash itself.
    if scope is not Scope.TRASH and not include_trashed:
        filters.append(Item.deleted.is_(False))

    if query.item_keys:
        filters.append(Item.key.in_(query.item_keys))

    if query.since:
        filters.append(Item.version > query.since)

    for expression in query.item_types:
        for value in expression.values:
            if not get_schema().is_valid_item_type(value):
                raise InvalidInputError(f"Invalid itemType '{value}'")
    filters += _item_type_filters(query.item_types)
    filters += await _tag_filters(session, library.id, query.tags)
    # A negation is not taken to ask for annotations, which almost never carry
    # tags or metadata of their own: upstream leaves them out of what it matches.
    if any(expression.negated for expression in (*query.item_types, *query.tags)):
        filters.append(Item.item_type != "annotation")

    if query.q:
        dialect = session.get_bind().dialect.name
        filters.append(_quick_search(query, library.id, dialect=dialect))

    if not to_parents:
        return select(Item).where(and_(*filters))

    # A child matched, so answer with the item it hangs under. An annotation
    # hangs under an attachment which hangs under the item, and that is as deep
    # as Zotero goes, so one join reaches the top from anywhere.
    parent = aliased(Item)
    top_level_id = func.coalesce(parent.parent_id, Item.parent_id, Item.id)
    # The library is restated on the parent and on the outer query although
    # every match is in it already: without it the planner joins and scans the
    # items of every library in the instance to map a handful of matches.
    matched = (
        select(distinct(top_level_id))
        .select_from(Item)
        .outerjoin(parent, and_(parent.id == Item.parent_id, parent.library_id == library.id))
        .where(and_(*filters))
    )

    # The parents themselves are held to the confinement too. A child inside the
    # grant can hang under a parent outside it -- an attachment filed nowhere
    # under an item filed nowhere -- and answering with that parent would be the
    # confinement leaking out through the very mapping that finds it.
    outer: list[ColumnElement[bool]] = [Item.library_id == library.id, Item.id.in_(matched)]
    outer += _confinement_filters(permit)
    if not _may_read_notes(permit):
        outer.append(~note_content())
    if published:
        # So is the scope itself: a published note under an unpublished item
        # would otherwise answer a search with that item, metadata and all.
        outer.append(Item.in_publications.is_(True))

    statement = select(Item).where(and_(*outer))
    if not include_trashed:
        # The match itself was untrashed, but its parent may not be, and a
        # listing that is not the trash should not surface it.
        statement = statement.where(Item.deleted.is_(False))
    return statement


async def item_ids_in_scope(
    session: AsyncSession,
    library: Library,
    query: ListQuery,
    scope: Scope = Scope.ALL,
    key: str | None = None,
    *,
    permit: Access | None = None,
) -> Select[Any]:
    """Return a ``SELECT`` of the item ids matching ``scope``.

    The tag endpoints count tags against a set of items, so they reuse the same
    filtering the item endpoints do rather than repeating it -- ``permit``
    included, which is what keeps a tag carried only by a hidden note, or only
    by an item outside a resource-scoped grant, out of a listing scoped to
    items.
    """
    statement = await build_item_query(session, library, query, scope, key, permit=permit)
    return statement.with_only_columns(Item.id)


async def list_items(
    session: AsyncSession,
    library: Library,
    query: ListQuery,
    scope: Scope = Scope.ALL,
    key: str | None = None,
    *,
    permit: Access | None = None,
) -> Page[Item]:
    """Return one page of items, together with the total number of matches."""
    query = _as_published(query, scope)
    statement = await build_item_query(session, library, query, scope, key, permit=permit)
    # Read by :func:`_read_creators` instead.
    statement = statement.options(lazyload(Item.creators))

    by_author = await _has_authorship(session, library, query.sort)

    def order(statement: Select[Any]) -> Select[Any]:
        return _apply_sort(statement, query, by_author=by_author)

    if query.q:
        rows, total = await counted_page(session, statement, query, order)
        objects = [row[0] for row in rows]
    else:
        objects = list(await session.scalars(paginate(order(statement), query)))
        total = await count_matches(session, statement, query, len(objects))

    await _read_creators(session, objects)
    return Page(objects=objects, total=total, library_version=library.version)


class ListedCreator(NamedTuple):
    """A creator of a listed item, read as columns rather than as an :class:`ItemCreator`."""

    position: int
    creator_type: str
    first_name: str | None
    last_name: str | None
    name: str | None

    @property
    def sort_name(self) -> str:
        """Return the name used for display and for sorting by creator."""
        return self.name or self.last_name or self.first_name or ""


async def _read_creators(session: AsyncSession, items: Sequence[Item]) -> None:
    """Give each of ``items`` its creators as :class:`ListedCreator` rows.

    Building an ORM object for each creator was most of the time a page took,
    and it ran on the event loop: fifty items with 5,000 creators each held
    every other request for seconds. A listing only reads them, so they are
    set as plain values and nothing tracks them. Only for read paths: the
    session must not write these items afterwards.
    """
    creators: dict[int, list[ListedCreator]] = {item.id: [] for item in items}
    if creators:
        # On the connection, because the session would pass each row through
        # the ORM's loading machinery too.
        connection = await session.connection()
        rows = await connection.execute(
            select(
                ItemCreator.item_id,
                ItemCreator.position,
                ItemCreator.creator_type,
                ItemCreator.first_name,
                ItemCreator.last_name,
                ItemCreator.name,
            )
            .where(ItemCreator.item_id.in_(id_list(creators)))
            .order_by(ItemCreator.item_id, ItemCreator.position)
        )
        for item_id, *values in rows:
            creators[item_id].append(ListedCreator._make(values))
    for item in items:
        set_committed_value(item, "creators", creators[item.id])


async def ordered_item_ids(
    session: AsyncSession,
    library: Library,
    query: ListQuery,
    scope: Scope = Scope.ALL,
    key: str | None = None,
    *,
    permit: Access | None = None,
) -> list[int]:
    """Return the ids of every item :func:`list_items` would page through, in its order.

    One column, with neither a count nor an offset: for a caller that wants
    every match and fetches the items itself, a batch at a time.
    """
    query = _as_published(query, scope)
    statement = await build_item_query(session, library, query, scope, key, permit=permit)
    by_author = await _has_authorship(session, library, query.sort)
    ordered = _apply_sort(statement, query, by_author=by_author)
    return list(await session.scalars(ordered.with_only_columns(Item.id)))


async def list_item_versions(
    session: AsyncSession,
    library: Library,
    query: ListQuery,
    scope: Scope = Scope.ALL,
    key: str | None = None,
    *,
    permit: Access | None = None,
) -> Page[tuple[str, int]]:
    """Return the ``(key, version)`` pairs of :func:`list_items`, in its order.

    What ``format=keys`` and ``format=versions`` need, read as two columns. A
    desktop client asks for every key in the library this way when it syncs, and
    loading each item whole -- every field, creator and relation -- to read two
    of its columns made that the slowest request it sends.
    """
    query = _as_published(query, scope)
    statement = await build_item_query(session, library, query, scope, key, permit=permit)

    by_author = await _has_authorship(session, library, query.sort)
    ordered = _apply_sort(statement, query, by_author=by_author)
    result = await session.execute(
        paginate(ordered.with_only_columns(Item.key, Item.version), query)
    )
    objects = [(item_key, version) for item_key, version in result.all()]

    return Page(
        objects=objects,
        total=await count_matches(session, statement, query, len(objects)),
        library_version=library.version,
    )


#: The predicate of a related-items link, which the desktop writes on both items.
RELATED = "dc:relation"


def item_uri(library: Library, key: str) -> str:
    """The URI an item is named by in another object's relations.

    ``zotero.org`` is a namespace here and not an address: the desktop's
    parser is anchored to it (``Zotero.URI.defaultPrefix``), so a URI naming
    this server would stop matching. See :mod:`altero.services.zoteroimport`.
    """
    kind = "users" if library.type is LibraryType.USER else "groups"
    return f"http://zotero.org/{kind}/{library.owner_id}/items/{key}"


async def get_item(
    session: AsyncSession,
    library: Library,
    key: str,
    *,
    permit: Access | None = None,
    related: bool = True,
) -> Item:
    """Return one item by key.

    A note that ``permit`` withholds is *not found* rather than forbidden, and
    says the same thing an absent key says: upstream's ``canAccessObject`` sends
    a note through the ``notes`` permission and the controller answers ``e404``
    for it, so a refusal never confirms that the note is there.

    An item outside a resource-scoped grant answers the same way and for the
    same reason. This is the single door every path to one item goes through --
    the item itself, its children, its tags, its full text, its file, and every
    write that names it -- so confining it here confines all of them.

    ``related=False`` leaves the fields, creators and relations unloaded, which
    saves three statements for a caller that needs only the row -- a parent
    being named, an existence check. Reading one of them afterwards fails
    loudly rather than querying.
    """
    statement = select(Item).where(Item.library_id == library.id, Item.key == key)
    if not related:
        statement = statement.options(
            lazyload(Item.fields), lazyload(Item.creators), lazyload(Item.relations)
        )
    item = await session.scalar(statement)
    if item is None:
        raise NotFoundError("Item does not exist")
    if not _may_read_notes(permit) and await is_note_content(session, item):
        raise NotFoundError("Item does not exist")
    confined = permit.collections if permit is not None else None
    if confined is not None and not await in_collections(session, item, confined):
        raise NotFoundError("Item does not exist")
    return item


async def get_items(
    session: AsyncSession, library: Library, keys: Sequence[str], *, permit: Access | None = None
) -> list[Item]:
    """Return the items ``keys`` name, in that order, as :func:`get_item` would one by one.

    One statement per chunk of keys rather than one per key. The first key that
    names nothing -- or nothing ``permit`` may see -- is not found.
    """
    found: dict[str, Item] = {}
    for chunk in chunked(list(keys)):
        statement = select(Item).where(Item.library_id == library.id, Item.key.in_(chunk))
        if not _may_read_notes(permit):
            statement = statement.where(~note_content())
        confined = permit.collections if permit is not None else None
        if confined is not None:
            statement = statement.where(confined_to_collections(confined))
        found.update((item.key, item) for item in await session.scalars(statement))
    for key in keys:
        if key not in found:
            raise NotFoundError("Item does not exist")
    return [found[key] for key in keys]


async def in_collections(session: AsyncSession, item: Item, collection_ids: frozenset[int]) -> bool:
    """Whether ``item`` is inside ``collection_ids``, by the same three rules.

    :func:`confined_to_collections` in the form a single item can be asked. The
    two are held together by ``tests/test_oauth_resources.py``, which asks both
    of every item in a library and fails if they ever disagree.
    """
    found = await session.scalar(
        select(Item.id).where(Item.id == item.id, confined_to_collections(collection_ids)).limit(1)
    )
    return found is not None


async def count_children(
    session: AsyncSession,
    items: Sequence[Item],
    *,
    permit: Access | None = None,
    published: bool = False,
) -> dict[int, int]:
    """Return how many non-trashed children each of ``items`` has, by item id.

    Items with no children are absent from the mapping, so callers read it with
    a default of zero.

    ``permit`` reaches here too, and has to: a count that still says three when
    only two children can be fetched is the one thing left telling a credential
    that a note is there. Upstream counts attachments instead of children for
    exactly that reason. A resource-scoped grant is counted the same way, though
    it can only ever agree -- a child of an item inside the grant is inside it.
    """
    if not items:
        return {}

    filters: list[ColumnElement[bool]] = [
        Item.parent_id.in_([item.id for item in items]),
        Item.deleted.is_(False),
    ]
    if not _may_read_notes(permit):
        filters.append(Item.item_type != "note")
    filters += _confinement_filters(permit)
    if published:
        # Upstream's numPublicationsChildren: what a reader can open.
        filters.append(Item.in_publications.is_(True))

    result = await session.execute(
        select(Item.parent_id, func.count()).where(and_(*filters)).group_by(Item.parent_id)
    )
    return {parent_id: count for parent_id, count in result.all() if parent_id is not None}


async def collection_keys_for(
    session: AsyncSession, items: Sequence[Item], *, permit: Access | None = None
) -> dict[int, list[str]]:
    """Return the keys of the collections each of ``items`` belongs to, by item id.

    Only those inside a collection-confined grant, for one: the others are
    collections it was kept out of, and their keys are theirs.
    """
    if not items:
        return {}

    statement = (
        select(CollectionItem.item_id, Collection.key)
        .join(Collection, Collection.id == CollectionItem.collection_id)
        .where(CollectionItem.item_id.in_([item.id for item in items]))
        .order_by(Collection.key)
    )
    if permit is not None and permit.collections is not None:
        statement = statement.where(Collection.id.in_(permit.collections))
    result = await session.execute(statement)

    keys: dict[int, list[str]] = {}
    for item_id, key in result.all():
        keys.setdefault(item_id, []).append(key)
    return keys


async def tags_for(
    session: AsyncSession, items: Sequence[Item]
) -> dict[int, list[tuple[str, int]]]:
    """Return the ``(name, type)`` pairs attached to each of ``items``, by item id."""
    if not items:
        return {}

    result = await session.execute(
        select(ItemTag.item_id, Tag.name, Tag.type)
        .join(Tag, Tag.id == ItemTag.tag_id)
        .where(ItemTag.item_id.in_([item.id for item in items]))
        .order_by(Tag.name)
    )

    tags: dict[int, list[tuple[str, int]]] = {}
    for item_id, name, type_ in result.all():
        tags.setdefault(item_id, []).append((name, type_))
    return tags


async def authors_for(session: AsyncSession, items: Sequence[Item]) -> dict[int, User]:
    """Return the accounts ``items`` name as their author, by user id.

    One query for a whole page rather than two per item. An id with no account
    behind it simply does not appear: somebody may have left, and the
    serialiser renders nothing for a name it cannot resolve, which is what
    upstream does when its own lookup fails.
    """
    wanted = {
        user_id
        for item in items
        for user_id in (item.created_by_user_id, item.last_modified_by_user_id)
        if user_id is not None
    }
    if not wanted:
        return {}

    found = await session.scalars(select(User).where(User.id.in_(wanted)))
    return {user.id: user for user in found}


#: Annotation types and parent content types schema 28 knew nothing of.
_NEWER_ANNOTATION_TYPES = frozenset({"underline", "text"})
_NEWER_ANNOTATED_TYPES = frozenset({"application/epub+zip", "text/html"})


async def newer_annotations(session: AsyncSession, items: Sequence[Item]) -> set[int]:
    """Return the ids of the annotations among ``items`` schema 28 cannot show.

    Underlines and text annotations, and any annotation on an EPUB or an HTML
    snapshot: what upstream's ``needsInvalidProp`` looks for.
    """
    annotations = [item for item in items if item.item_type == "annotation"]
    parent_ids = {item.parent_id for item in annotations if item.parent_id is not None}
    if not parent_ids:
        return set()

    rows = await session.execute(
        select(ItemField.item_id).where(
            ItemField.item_id.in_(parent_ids),
            ItemField.field == "contentType",
            ItemField.value.in_(_NEWER_ANNOTATED_TYPES),
        )
    )
    newer_parents = set(rows.scalars())
    return {
        item.id
        for item in annotations
        if item.parent_id in newer_parents
        or item.field_values().get("annotationType") in _NEWER_ANNOTATION_TYPES
    }


async def parent_keys_for(session: AsyncSession, items: Sequence[Item]) -> dict[int, str]:
    """Return the key of every parent named by ``items``, by parent id.

    Only the items that have a parent contribute, so a page of top-level items
    costs no query at all.
    """
    parent_ids = {item.parent_id for item in items if item.parent_id is not None}
    if not parent_ids:
        return {}

    result = await session.execute(select(Item.id, Item.key).where(Item.id.in_(parent_ids)))
    return {item_id: key for item_id, key in result.all()}
