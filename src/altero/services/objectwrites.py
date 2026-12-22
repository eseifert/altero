"""Creating, updating and deleting collections, saved searches and tags.

All three are the library's shared structure: nothing records who made a
collection, a saved search or a tag, because none of them belongs to anybody in
particular. That is what decides how the finer group permissions land here. A
member restricted to *adding* may make and change them and may remove none of
them; a member restricted to their *own items* may do none of it, having no way
to tell their own from anybody else's -- filing one of their items into a
collection somebody else made is a write to the item and stays allowed.
"""

from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, insert, literal, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from altero.db import chunked
from altero.errors import (
    ForbiddenError,
    InvalidInputError,
    MissingObjectError,
    NotFoundError,
    ValueTooLongError,
)
from altero.keys import coerce_key, is_valid_key
from altero.models import (
    Collection,
    CollectionItem,
    CollectionRelation,
    DeletedObjectType,
    Item,
    ItemTag,
    Library,
    SavedSearch,
    SearchCondition,
    Tag,
    TagType,
)
from altero.services import shares
from altero.services.auth import Access
from altero.services.collections import get_collection, subtree
from altero.services.deletions import forget_deletion, forget_deletions, record_deletion
from altero.services.items import note_content
from altero.services.writes import check_object_version, editable

#: Longest a collection name may be: the width of upstream's column and this one.
MAX_COLLECTION_NAME_LENGTH = 255

#: How much of a refused value upstream quotes back.
_QUOTED_LENGTH = 50


#: Longest a saved search's name may be: upstream refuses longer as too long.
MAX_SEARCH_NAME_LENGTH = 255

#: Longest a search condition and operator may be, as upstream counts them:
#: in bytes, with any ``/mode`` suffix still on the condition.
MAX_CONDITION_LENGTH = 50
MAX_OPERATOR_LENGTH = 25


def _check_condition_lengths(condition: str, operator: str) -> None:
    """Refuse a condition or operator upstream refuses, with its 400."""
    if len(condition.encode()) > MAX_CONDITION_LENGTH:
        raise InvalidInputError(
            f"Search condition cannot be longer than {MAX_CONDITION_LENGTH} characters"
        )
    if len(operator.encode()) > MAX_OPERATOR_LENGTH:
        raise InvalidInputError(
            f"Search operator cannot be longer than {MAX_OPERATOR_LENGTH} characters"
        )


MAX_CONDITION_VALUE_LENGTH = 255

#: The properties upstream's validateJSONCollection and validateJSONSearch
#: accept; anything else is "Invalid property", where it was dropped here.
COLLECTION_PROPERTIES = frozenset(
    {
        "key",
        "version",
        "collectionKey",
        "collectionVersion",
        "name",
        "parentCollection",
        "relations",
        "deleted",
    }
)
SEARCH_PROPERTIES = frozenset(
    {"key", "version", "searchKey", "searchVersion", "name", "conditions", "deleted"}
)


def check_properties(payload: dict[str, Any], allowed: frozenset[str]) -> None:
    """Refuse a property upstream does not know for this kind of object."""
    for name in payload:
        if name not in allowed:
            raise InvalidInputError(f"Invalid property '{name}'")


def _search_condition(condition: Any) -> tuple[str, str, str]:
    """One search condition, checked as upstream's validateJSONSearch does."""
    for name in ("condition", "operator", "value"):
        if not isinstance(condition, dict) or condition.get(name) is None:
            raise InvalidInputError(f"'{name}' property not provided for search condition")
    for name, value in condition.items():
        if not isinstance(value, str):
            raise InvalidInputError(f"'{name}' must be a string")
        if name not in ("condition", "operator", "value"):
            raise InvalidInputError(f"Invalid property '{name}' for search condition")
    if condition["condition"] == "":
        raise InvalidInputError("Search condition cannot be empty")
    if condition["operator"] == "":
        raise InvalidInputError("Search operator cannot be empty")
    _check_condition_lengths(condition["condition"], condition["operator"])
    if len(condition["value"].encode()) > MAX_CONDITION_VALUE_LENGTH:
        raise InvalidInputError(
            f"Search value cannot be longer than {MAX_CONDITION_VALUE_LENGTH} characters"
        )
    return condition["condition"], condition["operator"], condition["value"]


#: The widths of the relation columns. Upstream accepts only its own predicates
#: and Zotero URIs, which fit; this server accepts any, so it has to refuse what
#: would not fit rather than let the database fail the batch.
MAX_RELATION_PREDICATE_LENGTH = 64
MAX_RELATION_OBJECT_LENGTH = 255


def parse_relations(payload: dict[str, Any]) -> list[tuple[str, str]]:
    """Return a ``relations`` map as predicate-object pairs.

    A predicate may name one object or several, so a string and a list both
    arrive here and leave as pairs. An empty array is accepted in place of an
    empty object, which upstream allows explicitly "because it's annoying for
    some clients otherwise".
    """
    relations = payload.get("relations", {})
    if isinstance(relations, list) and not relations:
        return []
    if not isinstance(relations, dict):
        raise InvalidInputError("'relations' property must be an object")

    pairs: list[tuple[str, str]] = []
    for predicate, objects in relations.items():
        if len(str(predicate)) > MAX_RELATION_PREDICATE_LENGTH:
            raise InvalidInputError(
                f"Relation predicate '{str(predicate)[:_QUOTED_LENGTH]}\u2026' is longer than "
                f"{MAX_RELATION_PREDICATE_LENGTH} characters"
            )
        for obj in objects if isinstance(objects, list) else [objects]:
            if len(str(obj)) > MAX_RELATION_OBJECT_LENGTH:
                raise InvalidInputError(
                    f"Relation value '{str(obj)[:_QUOTED_LENGTH]}\u2026' is longer than "
                    f"{MAX_RELATION_OBJECT_LENGTH} characters"
                )
            pairs.append((str(predicate), str(obj)))
    # Once each: the pair is a row's key, so a repeat failed the whole batch on
    # the database. Upstream stores relations with INSERT IGNORE and so keeps
    # one; the desktop never sends a repeat, but other clients can.
    return list(dict.fromkeys(pairs))


def keeps(payload: dict[str, Any], name: str, *, partial: bool) -> bool:
    """Whether a property the payload does not mention keeps its stored value.

    ``PATCH`` leaves out what it does not change, so an absent property means
    "as before"; every other write path reads an absent property as a request to
    clear it.
    """
    return partial and name not in payload


def parse_deleted(payload: dict[str, Any]) -> bool:
    """Return the trash flag, rejecting anything that is not a boolean.

    Zotero trashes a collection or a saved search by setting this rather than
    by deleting the object, so it has to round-trip like any other property.
    Upstream accepts ``true``/``false`` and the integers 0 and 1, and refuses
    everything else -- a string "false" would otherwise be read as trashed.
    """
    value = payload.get("deleted", False)
    if not isinstance(value, bool) and value not in (0, 1):
        raise InvalidInputError("'deleted' must be a boolean")
    return bool(value)


def _collection_state(collection: Collection) -> tuple[Any, ...]:
    """Everything about a collection that a client can change."""
    return (
        collection.name,
        collection.parent_id,
        collection.deleted,
        tuple(sorted((r.predicate, r.object) for r in collection.relations)),
    )


def _search_state(search: SavedSearch) -> tuple[Any, ...]:
    return (
        search.name,
        search.deleted,
        tuple(
            (condition.position, condition.condition, condition.operator, condition.value)
            for condition in sorted(search.conditions, key=lambda c: c.position)
        ),
    )


def _check_key(payload: dict[str, Any], label: str) -> str | None:
    key = payload.get("key")
    if key is None or key == "":
        return None
    if not is_valid_key(str(key)):
        raise InvalidInputError(f"'{key}' is not a valid {label} key")
    return str(key)


async def save_collection(
    session: AsyncSession,
    library: Library,
    payload: dict[str, Any],
    version: int,
    *,
    key: str | None = None,
    require_version: bool = False,
    detect_unchanged: bool = False,
    replace: bool = True,
    permit: Access | None = None,
) -> Collection | None:
    """Create or update one collection.

    Args:
        detect_unchanged: Return ``None`` instead of writing when the payload
            describes what is already stored. Only the multi-object path asks
            for this, because only its response has somewhere to report it.
        replace: Whether properties the payload leaves out are cleared. ``PATCH``
            passes ``False``, so an absent property keeps what is stored.
        permit: What the caller may write, or ``None`` for a path with no
            credential to hold to.
    """
    if permit is not None:
        permit.require_change_structure()
    payload = editable(payload)
    check_properties(payload, COLLECTION_PROPERTIES)

    target_key = key or _check_key(payload, "collection")

    collection = None
    if target_key:
        collection = await session.scalar(
            select(Collection).where(
                Collection.library_id == library.id, Collection.key == target_key
            )
        )

    before = None
    partial = not replace and collection is not None
    if collection is None:
        if target_key:
            # As in `save_item`: a batch entry naming a key states its version.
            check_object_version(
                0,
                payload.get("version"),
                required=require_version and key is None,
                object_type="collection",
            )
        new_key = coerce_key(target_key)
        if target_key:
            # A key that comes back leaves the deletion log; see `save_item`.
            # Before the row is added, so the delete does not flush it early.
            await forget_deletion(session, library, DeletedObjectType.COLLECTION, new_key)
        collection = Collection(library_id=library.id, key=new_key, version=version)
        session.add(collection)
    else:
        check_object_version(
            collection.version,
            payload.get("version"),
            required=require_version,
            object_type="collection",
        )
        if detect_unchanged:
            before = _collection_state(collection)

    if not keeps(payload, "name", partial=partial):
        name = payload.get("name")
        if not isinstance(name, str) or not name:
            raise InvalidInputError("'name' property not provided")
        if len(name) > MAX_COLLECTION_NAME_LENGTH:
            # Upstream's `data.value` keeps the ellipsis of the message it is
            # read out of; the desktop quotes it beside the collection.
            quoted = f"{name[:_QUOTED_LENGTH]}\u2026"
            raise ValueTooLongError(f"Collection name '{quoted}' too long", value=quoted)
        collection.name = name

    collection.version = version
    if not keeps(payload, "deleted", partial=partial):
        trashing = parse_deleted(payload)
        if permit is not None and trashing and not collection.deleted:
            # The trash is where the desktop client's Delete Collection puts
            # things, so a member who may not remove may not put one there.
            permit.require_remove_structure()
        collection.deleted = trashing
    if not keeps(payload, "relations", partial=partial):
        collection.relations = [
            CollectionRelation(predicate=predicate, object=obj)
            for predicate, obj in parse_relations(payload)
        ]

    if not keeps(payload, "parentCollection", partial=partial):
        # `parentCollection` is false or absent for a top-level collection.
        parent = payload.get("parentCollection")
        if parent:
            if str(parent) == collection.key:
                raise InvalidInputError("Collection cannot be its own parent")
            # Without flushing what is assigned above, which would write the
            # collection here and again with its parent below.
            with session.no_autoflush:
                try:
                    parent_collection = await get_collection(session, library, str(parent))
                except NotFoundError:
                    raise MissingObjectError(
                        f"Parent collection {parent} not found", collection=str(parent)
                    ) from None
                # A collection moved into one of its own descendants would close
                # a loop, which two desktops moving collections across each
                # other arrange between them, and then neither could sync it.
                # Upstream moves that descendant to the top level first, in the
                # same version, and so does this.
                if collection.id is not None and parent_collection.id in {
                    entry.id for entry in await subtree(session, collection)
                }:
                    parent_collection.parent_id = None
                    parent_collection.version = version
            collection.parent_id = parent_collection.id
        else:
            collection.parent_id = None

    if before is not None and before == _collection_state(collection):
        return None

    await session.flush()
    return collection


async def delete_collections(
    session: AsyncSession,
    library: Library,
    keys: list[str],
    version: int,
    *,
    permit: Access | None = None,
) -> bool:
    """Remove collections, record the deletions, and say whether any was there."""
    if permit is not None:
        permit.require_remove_structure()

    removed = False
    for key in keys:
        collection = await session.scalar(
            select(Collection).where(Collection.library_id == library.id, Collection.key == key)
        )
        if collection is None:
            continue

        # Nested collections are promoted rather than removed with the parent,
        # which is what the client expects when a collection is deleted.
        children = await session.scalars(
            select(Collection).where(Collection.parent_id == collection.id)
        )
        for child in children:
            child.parent_id = collection.parent_id
            child.version = version

        await session.execute(
            delete(CollectionItem).where(CollectionItem.collection_id == collection.id)
        )
        # Any link sharing this collection goes with it. A share of something
        # that no longer exists is not a page that should answer 404 later; it
        # should stop existing at the moment the collection did. Subcollections
        # are promoted rather than removed, so their own links keep working.
        await shares.revoke_for_collections(session, [collection.id])
        await session.delete(collection)
        await record_deletion(session, library, DeletedObjectType.COLLECTION, key, version)
        removed = True
    return removed


async def save_search(
    session: AsyncSession,
    library: Library,
    payload: dict[str, Any],
    version: int,
    *,
    key: str | None = None,
    require_version: bool = False,
    detect_unchanged: bool = False,
    replace: bool = True,
    permit: Access | None = None,
) -> SavedSearch | None:
    """Create or update one saved search.

    Args:
        detect_unchanged: Return ``None`` rather than writing when the payload
            matches what is stored.
        replace: Whether properties the payload leaves out are cleared. ``PATCH``
            passes ``False``.
        permit: What the caller may write, or ``None`` for a path with no
            credential to hold to.
    """
    if permit is not None:
        permit.require_change_structure()
    payload = editable(payload)
    check_properties(payload, SEARCH_PROPERTIES)

    target_key = key or _check_key(payload, "search")

    search = None
    if target_key:
        search = await session.scalar(
            select(SavedSearch).where(
                SavedSearch.library_id == library.id, SavedSearch.key == target_key
            )
        )

    before = None
    partial = not replace and search is not None
    if search is None:
        if target_key:
            # As in `save_item`: a batch entry naming a key states its version.
            check_object_version(
                0,
                payload.get("version"),
                required=require_version and key is None,
                object_type="search",
            )
        new_key = coerce_key(target_key)
        if target_key:
            # A key that comes back leaves the deletion log; see `save_item`.
            # Before the row is added, so the delete does not flush it early.
            await forget_deletion(session, library, DeletedObjectType.SEARCH, new_key)
        search = SavedSearch(library_id=library.id, key=new_key, version=version)
        session.add(search)
    else:
        check_object_version(
            search.version, payload.get("version"), required=require_version, object_type="search"
        )
        if detect_unchanged:
            before = _search_state(search)

    if keeps(payload, "name", partial=partial):
        name = search.name
    else:
        name = payload.get("name")
        if not isinstance(name, str) or not name:
            raise InvalidInputError("'name' property not provided")
        if len(name) > MAX_SEARCH_NAME_LENGTH:
            raise ValueTooLongError(
                f"Search name cannot be longer than {MAX_SEARCH_NAME_LENGTH} characters"
            )

    if keeps(payload, "conditions", partial=partial):
        desired = tuple(
            (condition.position, condition.condition, condition.operator, condition.value)
            for condition in sorted(search.conditions, key=lambda c: c.position)
        )
    else:
        raw_conditions = payload.get("conditions", [])
        if not isinstance(raw_conditions, list) or not raw_conditions:
            raise InvalidInputError("'conditions' property not provided")

        conditions = [_search_condition(condition) for condition in raw_conditions]
        desired = tuple(
            (index, condition, operator, value)
            for index, (condition, operator, value) in enumerate(conditions)
        )

    deleted = (
        search.deleted if keeps(payload, "deleted", partial=partial) else parse_deleted(payload)
    )
    if permit is not None and deleted and not search.deleted:
        permit.require_remove_structure()

    if before is not None and before == (name, deleted, desired):
        # Compared before the conditions are replaced: assigning the list would
        # delete and reinsert every row to arrive at what is already there.
        return None

    search.name = name
    search.version = version
    search.deleted = deleted
    search.conditions = [
        SearchCondition(position=index, condition=condition, operator=operator, value=value)
        for index, condition, operator, value in desired
    ]

    await session.flush()
    return search


async def delete_searches(
    session: AsyncSession,
    library: Library,
    keys: list[str],
    version: int,
    *,
    permit: Access | None = None,
) -> bool:
    """Remove saved searches, record the deletions, and say whether any was there."""
    if permit is not None:
        permit.require_remove_structure()

    removed = False
    for key in keys:
        search = await session.scalar(
            select(SavedSearch).where(SavedSearch.library_id == library.id, SavedSearch.key == key)
        )
        if search is None:
            continue
        await session.delete(search)
        await record_deletion(session, library, DeletedObjectType.SEARCH, key, version)
        removed = True
    return removed


#: Longest a tag name may be, which is the width of the column the dataserver
#: gives it. The desktop client has a repair step of its own for tags that
#: outgrew it, so the limit is one it already knows about.
MAX_TAG_LENGTH = 255


def clean_tag_name(name: str) -> str:
    """Return a tag name fit to store, or refuse it.

    Trimmed, because the client trims both names before comparing them, and a
    tag differing from another only by a leading space is one nobody can tell
    apart in a list.
    """
    cleaned = name.strip()
    if not cleaned:
        raise InvalidInputError("Tag cannot be empty")
    if len(cleaned) > MAX_TAG_LENGTH:
        raise InvalidInputError(f"Tag cannot be longer than {MAX_TAG_LENGTH} characters")
    return cleaned


async def resolve_tag(session: AsyncSession, library: Library, name: str, type_: int) -> Tag:
    """Return the tag with this name and type, creating it if needed.

    Two requests can reach this at once with the same new tag. Rather than
    trusting the gap between looking and inserting, the unique constraint on
    (library, name, type) decides: whoever loses the race reads back the row the
    winner wrote.
    """
    tag = await session.scalar(
        select(Tag).where(Tag.library_id == library.id, Tag.name == name, Tag.type == type_)
    )
    if tag is not None:
        return tag
    return await _create_tag(session, library, name, type_)


async def resolve_tags(
    session: AsyncSession, library: Library, wanted: Sequence[tuple[str, int]]
) -> dict[tuple[str, int], Tag]:
    """:func:`resolve_tag` for several ``(name, type)`` pairs at once.

    The ones that exist are found by one statement per chunk of names rather
    than one per tag, and the rest are inserted together: a savepoint and a
    flush for each, as :func:`resolve_tag` takes, held the library's lock for
    half a minute over an item with thousands of new tags.
    """
    found = await _find_tags(session, library, {name for name, _type in wanted})
    missing = [pair for pair in dict.fromkeys(wanted) if pair not in found]
    if not missing:
        return found

    # A tag another request has just created is skipped rather than failing
    # the statement, and the lookup after it finds whichever row won.
    insert_ = sqlite_insert if session.get_bind().dialect.name == "sqlite" else pg_insert
    await session.execute(
        insert_(Tag).on_conflict_do_nothing(),
        [
            {"library_id": library.id, "key": coerce_key(None), "name": name, "type": type_}
            for name, type_ in missing
        ],
    )
    names = sorted({name for name, _type in missing})
    found.update(await _find_tags(session, library, names))
    # The names exist again, so the delete log must stop saying they went.
    await forget_deletions(session, library, DeletedObjectType.TAG, names)

    # What is still missing was not stored under the name asked for -- a NUL
    # that PostgreSQL removed, so the row is another name's -- or drew a key
    # already taken. One at a time settles both.
    for name, type_ in missing:
        if (name, type_) not in found:
            found[(name, type_)] = await _create_tag(session, library, name, type_)
    return found


async def _find_tags(
    session: AsyncSession, library: Library, names: Iterable[str]
) -> dict[tuple[str, int], Tag]:
    """Return the library's tags with any of ``names``, by name and type."""
    found: dict[tuple[str, int], Tag] = {}
    for chunk in chunked(sorted(names)):
        existing = await session.scalars(
            select(Tag).where(Tag.library_id == library.id, Tag.name.in_(chunk))
        )
        found.update(((tag.name, tag.type), tag) for tag in existing)
    return found


async def _create_tag(session: AsyncSession, library: Library, name: str, type_: int) -> Tag:
    """Create a tag that was not there a moment ago, or read back the one that now is."""
    lookup = select(Tag).where(Tag.library_id == library.id, Tag.name == name, Tag.type == type_)
    try:
        async with session.begin_nested():
            tag = Tag(library_id=library.id, key=coerce_key(None), name=name, type=type_)
            session.add(tag)
            await session.flush()
    except IntegrityError:
        tag = await session.scalar(lookup)
        if tag is None:  # pragma: no cover - the constraint fired for another reason
            raise

    # The name exists again, so the delete log must stop saying it went.
    await forget_deletion(session, library, DeletedObjectType.TAG, name)
    return tag


async def rename_tag(
    session: AsyncSession,
    library: Library,
    old_name: str,
    new_name: str,
    version: int,
    *,
    permit: Access | None = None,
) -> list[int]:
    """Rename every tag called ``old_name`` and return the items that changed.

    A tag has no existence apart from the items carrying it, so renaming one is
    a write to those items and to nothing else: each gets ``version`` and a new
    ``serverDateModified``, which is what tells a syncing client to fetch it and
    find the new name in its ``tags``. The client's own ``dateModified`` is left
    alone, because the client did not do this.

    What it leaves is **one tag under the new name**, carrying every item that
    was under either name. That is the whole of the operation, and it is what
    the desktop client's ``Zotero.Tags.rename`` leaves too, though it gets
    there for free: its ``tags`` table is unique on the name alone and puts the
    type on the item's link, so moving the links to the row for the new name
    cannot produce a second row called that. Here the type is on the tag, and a
    name can be two of them -- one added by hand, one by a translator -- so
    every one of those has to be collected up by hand:

    - Both tags of ``old_name`` are renamed, as ``DELETE ?tag=`` removes both.
    - Both tags of ``new_name`` are absorbed. Skipping the automatic one would
      leave the library with two tags called ``new_name``, which is the one
      outcome a rename must not have: the API would list the name twice and so
      would every tag selector reading it.
    - What survives is *manual*. The client sets ``type=0`` on every link it
      moves (``UPDATE OR REPLACE itemTags SET tagID=?, type=0``), so renaming
      is how an automatic tag stops being one.

    Every item under an absorbed tag changes -- it gains the new name, or loses
    a duplicate of it, or stops being automatic -- and so is returned and given
    ``version``. An item already under the surviving tag is untouched and is
    not: nothing about it is different afterwards.

    ``old_name`` must differ from ``new_name`` and must name a tag: the caller
    settles both before a version is spent, so that a request changing nothing
    does not move the library on.
    """
    if permit is not None:
        # A rename rewrites every item carrying the tag, whoever added them, so
        # it is the shared structure's rule and not any one item's. Renaming is
        # not removing: a member restricted to adding may do this.
        permit.require_change_structure()

    named = select(Tag).where(Tag.library_id == library.id, Tag.name.in_([old_name, new_name]))
    tags = list(await session.scalars(named))
    if not any(tag.name == old_name for tag in tags):
        raise NotFoundError("Tag not found")

    if permit is not None and not permit.notes:
        # Every carrier is rewritten, and a credential that cannot read notes
        # must not change one: refused whole, rather than splitting the tag
        # into the name it can see and the one it cannot.
        moved = [
            tag.id for tag in tags if not (tag.name == new_name and tag.type == int(TagType.MANUAL))
        ]
        on_notes = await session.scalar(
            select(Item.id)
            .join(ItemTag, ItemTag.item_id == Item.id)
            .where(ItemTag.tag_id.in_(moved), note_content())
            .limit(1)
        )
        if on_notes is not None:
            raise ForbiddenError("This tag is on notes, which this key cannot change")

    # Resolved after the query above, so a tag this call creates is not read
    # back as one to absorb.
    target = await resolve_tag(session, library, new_name, int(TagType.MANUAL))
    target.version = version
    absorbed = [tag for tag in tags if tag.id != target.id]

    # Every statement below names the items by the tags they carry rather than
    # by their ids, which for a tag on a large library are more than one
    # statement can bind.
    absorbed_ids = [tag.id for tag in absorbed]
    carrying = select(ItemTag.item_id).where(ItemTag.tag_id.in_(absorbed_ids))
    item_ids = sorted(set(await session.scalars(carrying)))

    if item_ids:
        now = datetime.now(UTC).replace(tzinfo=None, microsecond=0)
        await session.execute(
            update(Item)
            .where(Item.id.in_(carrying))
            .values(version=version, server_date_modified=now)
            .execution_options(synchronize_session="fetch")
        )
        already = aliased(ItemTag)
        await session.execute(
            insert(ItemTag).from_select(
                ["item_id", "tag_id"],
                select(ItemTag.item_id, literal(target.id))
                .where(
                    ItemTag.tag_id.in_(absorbed_ids),
                    ~select(already.item_id)
                    .where(already.item_id == ItemTag.item_id, already.tag_id == target.id)
                    .exists(),
                )
                .distinct(),
            )
        )

    for tag in absorbed:
        await session.execute(delete(ItemTag).where(ItemTag.tag_id == tag.id))
        await session.delete(tag)
    await session.flush()

    # The old name is gone from the library, and a client that syncs by asking
    # what was deleted has to hear about it exactly as it would for `DELETE
    # /tags?tag=`. The new name is not recorded however many tags went into it,
    # because it is still there -- and any entry saying otherwise is cleared,
    # here rather than only in `resolve_tag`, so that this holds whether or not
    # the surviving tag is one this call created.
    await forget_deletion(session, library, DeletedObjectType.TAG, new_name)
    await record_deletion(session, library, DeletedObjectType.TAG, old_name, version)
    return item_ids


async def delete_tags(
    session: AsyncSession,
    library: Library,
    names: list[str],
    version: int,
    *,
    permit: Access | None = None,
) -> bool:
    """Remove tags by name, detaching them from every item first.

    Returns whether anything changed.

    A credential that cannot read notes takes the tag off everything else and
    leaves it on the notes, which are not its to change. That is not refused,
    as a rename is: the desktop accepts only 204 or 412 for a deletion, and
    nothing is left half done that this credential can see.

    A name may exist twice, once manual and once automatic, and deleting by name
    removes both.

    Every item that carried one takes ``version`` and a new
    ``serverDateModified``, as upstream's ``Zotero_Tags::delete`` has it and
    as :func:`rename_tag` does: the desktop ignores ``deleted.tags``, so the
    changed items are all that tells it. Their ``dateModified`` stays the
    client's.
    """
    if permit is not None:
        permit.require_remove_structure()

    now = datetime.now(UTC).replace(tzinfo=None, microsecond=0)
    hidden = (
        select(Item.id).where(Item.library_id == library.id, note_content())
        if permit is not None and not permit.notes
        else None
    )
    changed = False
    for name in names:
        tags = list(
            await session.scalars(select(Tag).where(Tag.library_id == library.id, Tag.name == name))
        )
        kept = False
        for tag in tags:
            carrying = select(ItemTag.item_id).where(ItemTag.tag_id == tag.id)
            if hidden is not None:
                carrying = carrying.where(ItemTag.item_id.not_in(hidden))
            touched = list(
                await session.scalars(
                    update(Item)
                    .where(Item.id.in_(carrying))
                    .values(version=version, server_date_modified=now)
                    .returning(Item.id)
                    .execution_options(synchronize_session="fetch")
                )
            )
            links = delete(ItemTag).where(ItemTag.tag_id == tag.id)
            if hidden is not None:
                links = links.where(ItemTag.item_id.not_in(hidden))
            await session.execute(links)
            changed = changed or bool(touched)

            still = select(ItemTag.item_id).where(ItemTag.tag_id == tag.id).limit(1)
            if hidden is not None and await session.scalar(still) is not None:
                kept = True
                continue
            await session.delete(tag)
            changed = True

        if tags and not kept:
            await record_deletion(session, library, DeletedObjectType.TAG, name, version)
    return changed
