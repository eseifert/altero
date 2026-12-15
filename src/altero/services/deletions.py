"""The delete log behind ``/deleted?since=``."""

from collections.abc import Mapping, Sequence

from sqlalchemy import delete, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from altero.db import chunked
from altero.models import DeletedObject, DeletedObjectType, Library
from altero.services.auth import Access


def _empty() -> dict[str, list[str]]:
    """Return the shape of the answer, with nothing in it."""
    return {"collections": [], "items": [], "searches": [], "settings": [], "tags": []}


async def record_deletion(
    session: AsyncSession,
    library: Library,
    object_type: DeletedObjectType,
    key: str,
    version: int,
) -> None:
    """Note that ``key`` was removed at ``version``.

    Deleting a key that was deleted before moves the existing entry forward
    rather than adding a second one, matching the primary key the dataserver
    puts on this table.
    """
    existing = await session.scalar(
        select(DeletedObject).where(
            DeletedObject.library_id == library.id,
            DeletedObject.object_type == object_type,
            DeletedObject.key == key,
        )
    )
    if existing is not None:
        existing.version = version
        return

    session.add(
        DeletedObject(
            library_id=library.id,
            object_type=str(object_type),
            key=key,
            version=version,
        )
    )


async def record_deletions(
    session: AsyncSession,
    library: Library,
    object_type: DeletedObjectType,
    keys: Sequence[str],
    version: int,
    *,
    creators: Mapping[str, int | None] | None = None,
) -> None:
    """:func:`record_deletion` for many keys, in a few statements rather than a few per key.

    Args:
        creators: Who created each deleted group item, by key, for
            :func:`forget_deletion` to hand back if the key is re-created.
    """
    creators = creators or {}
    for chunk in chunked(keys):
        known = set(
            await session.scalars(
                select(DeletedObject.key).where(
                    DeletedObject.library_id == library.id,
                    DeletedObject.object_type == object_type,
                    DeletedObject.key.in_(chunk),
                )
            )
        )
        # One statement per creator rather than per key: a batch is
        # nearly always one person's items, or nobody's outside a group.
        by_creator: dict[int | None, list[str]] = {}
        for key in known:
            by_creator.setdefault(creators.get(key), []).append(key)
        for creator, same in by_creator.items():
            await session.execute(
                update(DeletedObject)
                .where(
                    DeletedObject.library_id == library.id,
                    DeletedObject.object_type == object_type,
                    DeletedObject.key.in_(same),
                )
                .values(version=version, created_by_user_id=creator)
            )
        fresh = [key for key in chunk if key not in known]
        if fresh:
            await session.execute(
                insert(DeletedObject),
                [
                    {
                        "library_id": library.id,
                        "object_type": str(object_type),
                        "key": key,
                        "version": version,
                        "created_by_user_id": creators.get(key),
                    }
                    for key in fresh
                ],
            )


async def forget_deletion(
    session: AsyncSession,
    library: Library,
    object_type: DeletedObjectType,
    key: str,
) -> int | None:
    """Drop any record that ``key`` was removed, because it exists again.

    Returns who created the object, if the record says: a group item
    re-created under its key keeps its creator, as upstream's
    ``Zotero_Item::save`` restores it from the same record.

    A tag is its name, so a name that comes back -- typed onto an item again,
    or arrived at by renaming another tag -- is the deleted tag returning. The
    entry has to go with it: a client that reads ``/deleted?since=`` after both
    changes would otherwise be told to remove the very tag the items it fetched
    in the same sync are carrying, and which of the two it applied last would
    decide whether the tag survived. The dataserver clears the same row for the
    same reason, in ``Zotero_Tag::save``.
    """
    forgotten = await session.execute(
        delete(DeletedObject)
        .where(
            DeletedObject.library_id == library.id,
            DeletedObject.object_type == object_type,
            DeletedObject.key == key,
        )
        .returning(DeletedObject.created_by_user_id)
    )
    return forgotten.scalar_one_or_none()


async def forget_deletions(
    session: AsyncSession,
    library: Library,
    object_type: DeletedObjectType,
    keys: Sequence[str],
) -> None:
    """:func:`forget_deletion` for many keys, in a statement per chunk rather than per key."""
    for chunk in chunked(keys):
        await session.execute(
            delete(DeletedObject).where(
                DeletedObject.library_id == library.id,
                DeletedObject.object_type == object_type,
                DeletedObject.key.in_(chunk),
            )
        )


async def list_deletions(
    session: AsyncSession,
    library: Library,
    since: int,
    *,
    permit: Access | None = None,
) -> dict[str, list[str]]:
    """Return everything removed since ``since``, grouped by object type.

    Every group is present even when empty, so a client can iterate the response
    without checking for missing keys.

    A credential confined to some collections is told nothing was removed, and
    that is the only sound answer this table can give one. What is left of a
    deleted object is its key: the row that said which collections it was in
    went with it, so there is no way to ask whether it was inside the grant.
    Answering with the keys anyway would hand an application a running list of
    everything removed from the parts of the library it was not given.
    ``docs/compatibility.md`` records it.
    """
    if permit is not None and permit.collections is not None:
        return _empty()

    # Two columns rather than the rows: a library's log runs to thousands of
    # entries, and building an object for each was most of the request.
    result = await session.execute(
        select(DeletedObject.object_type, DeletedObject.key)
        .where(DeletedObject.library_id == library.id, DeletedObject.version > since)
        .order_by(DeletedObject.key)
    )

    grouped = _empty()
    plural = {
        DeletedObjectType.COLLECTION: "collections",
        DeletedObjectType.ITEM: "items",
        DeletedObjectType.SEARCH: "searches",
        DeletedObjectType.SETTING: "settings",
        DeletedObjectType.TAG: "tags",
    }
    for object_type, key in result.tuples():
        group = plural.get(DeletedObjectType(object_type))
        if group:
            grouped[group].append(key)
    return grouped
