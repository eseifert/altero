"""Reading tags out of a library.

Tags are counted and filtered against a set of items, so the same code serves
``/tags`` and the tag listings scoped to an item, a collection or the trash.
"""

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, Select, and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from altero.db import like
from altero.errors import InvalidInputError, NotFoundError
from altero.models import Item, ItemTag, Library, Tag
from altero.query import Direction, ListQuery, TagSearchMode
from altero.services.auth import Access
from altero.services.items import Page, confined_to_collections, counted_page


@dataclass(frozen=True, slots=True)
class TagSummary:
    """A tag together with the counts the response reports."""

    name: str
    type: int
    num_items: int
    version: int
    #: When an item carrying this tag last changed, which is the only sense in
    #: which a tag has a modification time of its own. Atom entries need one;
    #: the JSON shape of a tag does not carry it.
    last_modified: datetime | None = None


def _name_filter(query: ListQuery, *, dialect: str) -> ColumnElement[bool] | None:
    """Return the predicate for a quick search over tag names.

    Case must match: the dataserver compares names in a binary collation, and
    the desktop's Local API with ``String.includes``. The pattern is still a
    ``LIKE`` pattern, as upstream's is.
    """
    if not query.q:
        return None
    if query.qmode == TagSearchMode.STARTS_WITH:
        return like(Tag.name, f"{query.q}%", dialect=dialect)
    return like(Tag.name, f"%{query.q}%", dialect=dialect)


def _named(query: ListQuery) -> list[str] | None:
    """Return the names ``tag=a || b`` restricts a tag listing to, if it does.

    Upstream's ``Zotero_Tags::search``: the names exactly as given, split on
    `` || ``, with no negation; asking twice is refused, as both at once would
    match nothing.
    """
    given = [value for name, value in query.raw if name == "tag"]
    if len(given) > 1:
        raise InvalidInputError("Cannot specify 'tag' more than once")
    if not given or not given[0]:
        return None
    return given[0].split(" || ")


#: A tag type as ``tagType`` names it, and what separates the types it names.
#: No longer than the column holds: a number past it matches nothing, and binding
#: it is an error in the driver rather than an answer.
_WHOLE = re.compile(r"[+-]?\d{1,9}")
_OR = re.compile(r"\s+\|\|\s+")


def _typed(query: ListQuery) -> list[ColumnElement[bool]]:
    """Return what ``tagType`` restricts a tag listing to.

    Upstream's ``Zotero_Tags::search``: each value is split on `` || `` and
    negated by a leading ``-``, and the types asked for and those refused are
    each pooled, however many times the parameter is given. A value that is not
    a whole number names no type.
    """
    wanted: list[int | None] = []
    refused: list[int | None] = []
    for name, value in query.raw:
        value = value.strip()
        if name != "tagType" or not value:
            continue
        negated = value.startswith("-")
        if negated or value.startswith("\\-"):
            value = value[1:]
        parts = [int(part) if _WHOLE.fullmatch(part) else None for part in _OR.split(value)]
        (refused if negated else wanted).extend(parts)

    tag_type = func.coalesce(Tag.type, 0)
    filters: list[ColumnElement[bool]] = []
    if wanted:
        filters.append(tag_type.in_([part for part in wanted if part is not None]))
    if refused:
        filters.append(tag_type.not_in([part for part in refused if part is not None]))
    return filters


def _apply_sort(statement: Select[Any], query: ListQuery, count: Any) -> Select[Any]:
    column = count if query.sort == "numItems" else Tag.name
    ordering = column.desc() if query.direction is Direction.DESCENDING else column.asc()
    return statement.order_by(ordering, Tag.name.asc())


async def list_tags(
    session: AsyncSession,
    library: Library,
    query: ListQuery,
    *,
    item_scope: Select[Any] | None = None,
    permit: Access | None = None,
    name: str | None = None,
) -> Page[TagSummary]:
    """Return one page of tags.

    Args:
        name: The name every tag listed must have, exactly. A manual and an
            automatic tag may share one.
        item_scope: A ``SELECT`` of item ids the tags must be attached to. When
            omitted, every tag in the library is considered.
        permit: What the caller may see. A tag has no existence apart from the
            items carrying it, so a resource-scoped grant narrows the *items*
            the count runs over -- and a tag left carrying none of them stops
            existing, which is what keeps the library's tag list from
            describing the collections the grant excluded. The listing scoped
            to an item set gets this through ``item_scope`` as well; both are
            applied, and neither can widen the other.
    """
    filters: list[ColumnElement[bool]] = [Tag.library_id == library.id]
    if query.since:
        filters.append(Tag.version > query.since)
    if (names := _named(query)) is not None:
        filters.append(Tag.name.in_(names))
    if name is not None:
        filters.append(Tag.name == name)
    filters.extend(_typed(query))
    dialect = session.get_bind().dialect.name
    if (name_filter := _name_filter(query, dialect=dialect)) is not None:
        filters.append(name_filter)

    # The items are counted per tag first and the tags joined to the counts
    # afterwards. Joined the other way, with the item scope as an IN list, SQLite
    # loops over the tags and probes every scoped item for each one -- a minute
    # on a library of 30k items, until the planner happens to have statistics.
    # The tag filters stay outside: handed to the count as a list of tag ids,
    # they send SQLite back to probing every item for each tag.
    item_filters: list[ColumnElement[bool]] = [Item.library_id == library.id]
    if item_scope is not None:
        item_filters.append(ItemTag.item_id.in_(item_scope))
    if permit is not None and permit.collections is not None:
        item_filters.append(confined_to_collections(permit.collections))

    counts = (
        select(
            ItemTag.tag_id,
            func.count(ItemTag.item_id).label("num_items"),
            func.max(Item.server_date_modified).label("modified"),
        )
        .join(Item, Item.id == ItemTag.item_id)
        .where(and_(*item_filters))
        .group_by(ItemTag.tag_id)
        .subquery()
    )
    count = counts.c.num_items
    statement = (
        select(Tag.name, Tag.type, count, Tag.version, counts.c.modified)
        .join(counts, counts.c.tag_id == Tag.id)
        .where(and_(*filters))
    )

    rows, total = await counted_page(
        session, statement, query, lambda statement: _apply_sort(statement, query, count)
    )
    summaries = [
        TagSummary(
            name=name,
            type=tag_type or 0,
            num_items=num_items,
            version=version,
            last_modified=modified,
        )
        for name, tag_type, num_items, version, modified in rows
    ]
    return Page(objects=summaries, total=total, library_version=library.version)


async def get_tag(
    session: AsyncSession, library: Library, name: str, *, permit: Access | None = None
) -> TagSummary:
    """Return one tag by name.

    A tag carried by nothing the caller may see is *not found*, which is the
    same answer a tag nobody has typed gets: the count would otherwise be zero
    and the tag would still be there, saying that something outside the grant
    carries it.
    """
    filters: list[ColumnElement[bool]] = [Tag.library_id == library.id, Tag.name == name]
    if permit is not None and permit.collections is not None:
        filters.append(confined_to_collections(permit.collections))

    row = (
        await session.execute(
            select(
                Tag.name,
                Tag.type,
                func.count(ItemTag.item_id),
                Tag.version,
                func.max(Item.server_date_modified),
            )
            .join(ItemTag, ItemTag.tag_id == Tag.id)
            .join(Item, Item.id == ItemTag.item_id)
            .where(and_(*filters))
            .group_by(Tag.id, Tag.name, Tag.type, Tag.version)
        )
    ).first()

    if row is None:
        raise NotFoundError("Tag not found")

    tag_name, tag_type, num_items, version, modified = row
    return TagSummary(
        name=tag_name,
        type=tag_type or 0,
        num_items=num_items,
        version=version,
        last_modified=modified,
    )


def items_in_library(library: Library) -> Select[Any]:
    """Return a ``SELECT`` of every non-trashed item id in ``library``."""
    return select(Item.id).where(Item.library_id == library.id, Item.deleted.is_(False))
