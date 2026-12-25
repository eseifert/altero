"""Moving a whole library out of one instance and into another.

The requirement that shapes all of this is exactness. A library is not a bag of
objects, it is a set of objects at particular versions, and clients remember
those versions: a restore that renumbers them looks like it worked and then
locks out every client that had synced against the original, in both directions
at once. So the archive carries versions -- the library's and every object's --
along with the timestamps the client supplied, the deletion log that lets a
client tell a removed object from one it never fetched, and the attachment bytes
without which every attachment points at nothing.

Accounts and credentials are deliberately not in it. An archive is a library,
not a user: it can be restored under a different account on a different server,
and it cannot leak an API key by being copied around.
"""

import asyncio
import re
import time
import zipfile
import zlib
from collections import defaultdict
from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime
from pathlib import Path
from typing import IO, Any

import esjson as json
from sqlalchemy import Integer, Select, String, bindparam, delete, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from altero import __version__
from altero.errors import InvalidInputError, NotFoundError, RequestTooLargeError
from altero.models import (
    Collection,
    CollectionItem,
    CollectionRelation,
    CollectionShare,
    DeletedObject,
    FullText,
    Item,
    ItemCreator,
    ItemField,
    ItemRelation,
    ItemTag,
    Library,
    LibraryType,
    MergeUndo,
    SavedSearch,
    SearchCondition,
    Setting,
    StorageDownload,
    StorageUpload,
    Tag,
)
from altero.services import duplicates, itemdata, storage, storelayout, writes

#: Bumped when the archive layout changes in a way an older altero cannot read.
FORMAT_VERSION = 1

MANIFEST = "manifest.json"
FILE_PREFIX = "files/"

#: How many rows an export reads from the database, and writes, at once.
READ_BATCH = 200

#: The same for the indexed text of attachments, up to half a megabyte each.
TEXT_BATCH = 10

#: The JSON documents an archive holds, besides its manifest.
DOCUMENTS = (
    "items.json",
    "collections.json",
    "searches.json",
    "tags.json",
    "settings.json",
    "fulltext.json",
    "deleted.json",
)

#: The largest JSON document an uploaded archive may hold, uncompressed, unless
#: the operator sets ``restore_document_mb``. An
#: item is about 2.5 KB of it, written as an export writes it and with an
#: abstract, so this holds the items of a library of 100,000. Each is parsed
#: whole and held, at several times its size and some 25 times for a document
#: of nothing but empty objects.
DOCUMENT_LIMIT = 256 * 1024 * 1024

#: The most all of an uploaded archive's documents may hold together, unless
#: the operator sets ``restore_documents_mb``: they are all parsed before any
#: is restored.
DOCUMENTS_LIMIT = 384 * 1024 * 1024

#: The largest manifest any archive may hold. One names a library and counts
#: its contents; it is read before anything else, the command line's too.
MANIFEST_LIMIT = 1024 * 1024

#: How far an entry of an uploaded archive may expand, against its compressed
#: size. PDFs barely compress and a library's JSON shrinks about tenfold, while
#: deflated zeros or whitespace -- what a bomb is made of -- shrink a
#: thousandfold, so a few kilobytes would otherwise parse into gigabytes of
#: memory or fill the disk.
EXPANSION_RATIO = 100

#: What any entry may expand to, however small it is compressed, and how far
#: all of them together may expand beyond that ratio.
EXPANSION_FLOOR = 1024 * 1024

#: The most the list of an uploaded archive's entries may take. An entry an
#: export writes takes 85 bytes of it, so this is some 700,000 files.
DIRECTORY_LIMIT = 64 * 1024 * 1024

#: What reading an archive's entry raises when its bytes are not what its
#: directory promised: a bad checksum, a broken stream, a cipher.
_DAMAGED = (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, NotImplementedError)

#: An archived file is named by its digest, and that name is joined onto the
#: file store's root to decide where it lands. Anything that is not a digest is
#: refused: ``files/../../..`` in a hand-made archive would otherwise write
#: wherever the server can. It matters more now than it did when only an
#: administrator at a shell could restore one -- the browser can too.
_DIGEST = re.compile(r"[0-9a-fA-F]{32}")


def _moment(value: datetime) -> str:
    return value.isoformat()


def _parse(value: str) -> datetime:
    return datetime.fromisoformat(value)


async def _resolve(session: AsyncSession, library_type: LibraryType, owner_id: int) -> Library:
    library = await session.scalar(
        select(Library).where(Library.type == library_type, Library.owner_id == owner_id)
    )
    if library is None:
        raise NotFoundError(f"No {library_type.value} library with id {owner_id}")
    return library


async def export_library(
    session: AsyncSession,
    *,
    library_type: LibraryType,
    owner_id: int,
    storage_root: Path,
    destination: Path,
) -> Path:
    """Write the whole of one library to ``destination`` and return the path."""
    await storelayout.ensure_current(session, storage_root)
    # Own the snapshot transaction so it ends once the archive is built,
    # before a browser starts a potentially slow download. Reusing the caller's
    # transaction would hold it for the whole response lifetime. The caller's
    # connection is given back first: exports that each held one while waiting
    # for a second could all wait for one another.
    await session.commit()
    async with AsyncSession(session.bind, expire_on_commit=False) as snapshot:
        return await _export_snapshot(
            snapshot,
            library_type=library_type,
            owner_id=owner_id,
            storage_root=storage_root,
            destination=destination,
        )


async def _export_snapshot(
    session: AsyncSession,
    *,
    library_type: LibraryType,
    owner_id: int,
    storage_root: Path,
    destination: Path,
) -> Path:
    """Read all tables at one library version, without holding writers back.

    One transaction that sees the database as of one moment, rather than the
    library's lock: on SQLite that lock is the whole database's, and every
    other account's write waited for the export, and then failed with 503.
    A write committed while it reads is not in the archive, neither half of
    it, and the version recorded is the one the rows were read at.
    """
    await _begin_snapshot(session)
    library = await _resolve(session, library_type, owner_id)

    item_keys = {
        item_id: key
        for item_id, key in await session.execute(
            select(Item.id, Item.key).where(Item.library_id == library.id)
        )
    }
    collection_keys = {
        collection_id: key
        for collection_id, key in await session.execute(
            select(Collection.id, Collection.key).where(Collection.library_id == library.id)
        )
    }

    # Joined rather than named by id: a library can have more collections or
    # tags than one statement can bind. Grouped in one pass, so each collection
    # and tag below finds its items without reading every row again.
    membership: defaultdict[int, list[str]] = defaultdict(list)
    for collection_id, item_id in await session.execute(
        select(CollectionItem.collection_id, CollectionItem.item_id)
        .join(Collection, Collection.id == CollectionItem.collection_id)
        .where(Collection.library_id == library.id)
    ):
        membership[collection_id].append(item_keys[item_id])
    item_tags: defaultdict[int, list[str]] = defaultdict(list)
    for tag_id, item_id in await session.execute(
        select(ItemTag.tag_id, ItemTag.item_id)
        .join(Tag, Tag.id == ItemTag.tag_id)
        .where(Tag.library_id == library.id)
    ):
        item_tags[tag_id].append(item_keys[item_id])

    # Attachments are stored once per digest, so the archive carries them the
    # same way: two items sharing a file do not carry it twice.
    # The bytes registered for each attachment, not the digest it claims: an
    # export would otherwise carry any file a claim could name.
    digests = [
        digest
        for digest in await session.scalars(
            select(Item.registered_md5)
            .where(Item.library_id == library.id, Item.registered_md5.is_not(None))
            .distinct()
        )
        if digest
    ]
    present = await asyncio.to_thread(_present, storage_root, sorted(digests))

    def mine[Row: (Item, Collection, SavedSearch, Tag, Setting, FullText, DeletedObject)](
        model: type[Row],
    ) -> Select[Row]:
        return select(model).where(model.library_id == library.id)

    destination.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as bundle:
        counts = {
            "items": await _write_document(
                session,
                bundle,
                "items.json",
                mine(Item).order_by(Item.id),
                lambda item: _item_record(item, item_keys),
            ),
            "collections": await _write_document(
                session,
                bundle,
                "collections.json",
                mine(Collection).order_by(Collection.id),
                lambda collection: _collection_record(
                    collection, collection_keys, membership.get(collection.id, [])
                ),
            ),
            "searches": await _write_document(
                session,
                bundle,
                "searches.json",
                mine(SavedSearch).order_by(SavedSearch.id),
                _search_record,
            ),
            "tags": await _write_document(
                session,
                bundle,
                "tags.json",
                mine(Tag).order_by(Tag.id),
                lambda tag: _tag_record(tag, item_tags.get(tag.id, [])),
            ),
            "settings": await _write_document(
                session, bundle, "settings.json", mine(Setting), _setting_record
            ),
            "fulltext": await _write_document(
                session,
                bundle,
                "fulltext.json",
                mine(FullText),
                lambda text: _fulltext_record(text, item_keys),
                batch=TEXT_BATCH,
            ),
            "deleted": await _write_document(
                session, bundle, "deleted.json", mine(DeletedObject), _deletion_record
            ),
        }

        manifest = {
            "format": FORMAT_VERSION,
            "altero": __version__,
            "library": {
                "type": library.type.value,
                "id": library.owner_id,
                "version": library.version,
            },
            "name": library.name,
            "counts": counts | {"files": len(present)},
        }

        # The snapshot is complete, so it is let go before the files are
        # copied: that takes as long as they are large, and on SQLite a reader
        # held open keeps the write-ahead log from being folded back. The files
        # need no snapshot, being stored by their content and never changed.
        await session.commit()
        await asyncio.to_thread(_write_files, bundle, manifest, present)
    return destination


async def _write_document[Row](
    session: AsyncSession,
    bundle: zipfile.ZipFile,
    name: str,
    statement: Select[Row],
    record: Callable[[Row], dict[str, Any]],
    *,
    batch: int = READ_BATCH,
) -> int:
    """Write a record for every row as one JSON document; return how many.

    A batch is read, written and let go before the next, so an export takes the
    memory of a batch rather than of the library. Writing happens in a thread
    and reading gives way between two batches, so the server answers whoever
    else is asking.
    """
    written = 0
    result = await session.stream_scalars(statement.execution_options(yield_per=batch))
    entry = zipfile.ZipInfo(name, date_time=time.localtime()[:6])
    entry.compress_type = zipfile.ZIP_DEFLATED
    # Its size is not known beforehand, and may pass what a plain entry holds.
    with bundle.open(entry, "w", force_zip64=True) as document:
        async for rows in result.partitions():
            await asyncio.to_thread(_write_records, document, rows, record, written == 0)
            written += len(rows)
        document.write(b"\n]" if written else b"[]")
    return written


def _write_records[Row](
    document: IO[bytes],
    rows: Sequence[Row],
    record: Callable[[Row], dict[str, Any]],
    first: bool,
) -> None:
    """Continue a JSON list with a batch of records.

    Every row is loaded with all it holds, so nothing here asks the session,
    which is another thread's, for more.
    """
    # As UTF-8: escaped, a text in Chinese or Greek took twice its size, and a
    # library's own archive could pass the limit for restoring it.
    text = json.dumps([record(row) for row in rows], indent=2, ensure_ascii=False)
    document.write((("[" if first else ",") + text[1:-2]).encode())


def _item_record(item: Item, keys: dict[int, str]) -> dict[str, Any]:
    return {
        "key": item.key,
        "version": item.version,
        "itemType": item.item_type,
        "parent": keys.get(item.parent_id) if item.parent_id else None,
        "deleted": item.deleted,
        "inPublications": item.in_publications,
        "sortTitle": item.sort_title,
        "sortCreator": item.sort_creator,
        "sortDate": item.sort_date,
        "dateAdded": _moment(item.date_added),
        "dateModified": _moment(item.date_modified),
        "serverDateModified": _moment(item.server_date_modified),
        "registeredMd5": item.registered_md5,
        "registeredZip": item.registered_zip,
        "fields": [{"field": f.field, "value": f.value} for f in item.fields],
        "creators": [
            {
                "position": c.position,
                "creatorType": c.creator_type,
                "firstName": c.first_name,
                "lastName": c.last_name,
                "name": c.name,
            }
            for c in item.creators
        ],
        "relations": [{"predicate": r.predicate, "object": r.object} for r in item.relations],
    }


def _collection_record(
    collection: Collection, keys: dict[int, str], members: list[str]
) -> dict[str, Any]:
    return {
        "key": collection.key,
        "version": collection.version,
        "name": collection.name,
        "parent": keys.get(collection.parent_id) if collection.parent_id else None,
        "deleted": collection.deleted,
        "dateAdded": _moment(collection.date_added),
        "dateModified": _moment(collection.date_modified),
        "serverDateModified": _moment(collection.server_date_modified),
        "items": sorted(members),
        "relations": [{"predicate": r.predicate, "object": r.object} for r in collection.relations],
    }


def _search_record(search: SavedSearch) -> dict[str, Any]:
    return {
        "key": search.key,
        "version": search.version,
        "name": search.name,
        "deleted": search.deleted,
        "dateAdded": _moment(search.date_added),
        "dateModified": _moment(search.date_modified),
        "serverDateModified": _moment(search.server_date_modified),
        "conditions": [
            {
                "position": c.position,
                "condition": c.condition,
                "operator": c.operator,
                "value": c.value,
            }
            for c in search.conditions
        ],
    }


def _tag_record(tag: Tag, members: list[str]) -> dict[str, Any]:
    return {
        "key": tag.key,
        "name": tag.name,
        "type": tag.type,
        "version": tag.version,
        "dateAdded": _moment(tag.date_added),
        "dateModified": _moment(tag.date_modified),
        "serverDateModified": _moment(tag.server_date_modified),
        "items": sorted(members),
    }


def _setting_record(setting: Setting) -> dict[str, Any]:
    return {"name": setting.name, "value": setting.value, "version": setting.version}


def _fulltext_record(text: FullText, keys: dict[int, str]) -> dict[str, Any]:
    return {
        "item": keys[text.item_id],
        "content": text.content,
        "version": text.version,
        "indexedChars": text.indexed_chars,
        "totalChars": text.total_chars,
        "indexedPages": text.indexed_pages,
        "totalPages": text.total_pages,
    }


def _deletion_record(record: DeletedObject) -> dict[str, Any]:
    return {
        "objectType": record.object_type,
        "key": record.key,
        "version": record.version,
        "deleted": _moment(record.deleted),
    }


async def _begin_snapshot(session: AsyncSession) -> None:
    """Begin a transaction in which every read sees the database as of the first.

    PostgreSQL's ``REPEATABLE READ`` is that. SQLite in WAL mode reads one
    snapshot per transaction, but its driver begins one only before a write,
    leaving each read its own; so the transaction is begun by hand, deferred,
    which takes no lock that a writer waits for.
    """
    if session.get_bind().dialect.name == "sqlite":
        connection = await session.connection()
        await connection.exec_driver_sql("BEGIN")
    else:
        await session.connection(execution_options={"isolation_level": "REPEATABLE READ"})


def _present(storage_root: Path, digests: list[str]) -> list[tuple[str, Path]]:
    """The stored files among ``digests``, with where each one is."""
    # A non-digest md5 is a poisoned row; it names no file this server holds,
    # so it is skipped rather than left to `file_path` to refuse.
    found = [
        (digest, storage.file_path(storage_root, digest))
        for digest in digests
        if storage.is_file_digest(digest)
    ]
    return [(digest, path) for digest, path in found if path.is_file()]


def _write_files(
    bundle: zipfile.ZipFile, manifest: dict[str, Any], present: list[tuple[str, Path]]
) -> None:
    """Write the manifest and the attached files. The documents are deflated;
    the files are stored as they are, because a PDF or a snapshot ZIP barely
    compresses and deflating them was most of an export's time."""
    bundle.writestr(MANIFEST, json.dumps(manifest, indent=2))
    for digest, path in present:
        try:
            bundle.write(path, f"{FILE_PREFIX}{digest}", compress_type=zipfile.ZIP_STORED)
        except FileNotFoundError:
            # Removed with its attachment since the snapshot was taken, now
            # that the lock no longer holds writers back. The restore then
            # gives that attachment no file, as for any it does not carry.
            continue


def read_manifest(archive: Path, *, directory_limit: int | None = None) -> dict[str, Any]:
    """Return what an archive says it holds, without restoring any of it.

    Separate from the restore so a caller can say what is about to happen --
    which library, how many items, how many files -- before anything is
    written. The checks live here too, so an archive this altero cannot read is
    refused by the reading rather than partway through the writing.

    ``directory_limit`` holds the list of the archive's entries to that many
    bytes: it is read whole, and every entry in it is an object.
    """
    if not archive.is_file():
        raise NotFoundError(f"No archive at {archive}")

    try:
        if directory_limit is not None and _directory_size(archive) > directory_limit:
            raise RequestTooLargeError("That archive holds too many files")
        with zipfile.ZipFile(archive) as bundle:
            # The size the entry declares is the most zipfile will inflate of
            # it, so it can be judged before anything is read.
            if bundle.getinfo(MANIFEST).file_size > MANIFEST_LIMIT:
                raise InvalidInputError("That archive's manifest is too large")
            manifest = json.loads(bundle.read(MANIFEST))
            names = bundle.namelist()
    except (*_DAMAGED, KeyError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise InvalidInputError("That file is not an altero library archive") from error

    if not isinstance(manifest, dict):
        raise InvalidInputError("The archive manifest must be a JSON object")
    if manifest.get("format") != FORMAT_VERSION:
        raise InvalidInputError(
            f"Unsupported archive format {manifest.get('format')}; "
            f"this altero reads {FORMAT_VERSION}"
        )
    if not isinstance(manifest.get("library"), dict):
        raise InvalidInputError("That archive does not say which library it holds")

    for entry in names:
        if entry.startswith(FILE_PREFIX) and not _DIGEST.fullmatch(entry[len(FILE_PREFIX) :]):
            raise InvalidInputError(f"That archive holds a file with an impossible name: {entry}")

    return manifest


def _directory_size(archive: Path) -> int:
    """Return how long the list of ``archive``'s entries says it is.

    Read from the record at the end of the file as zipfile reads it, which goes
    by the same number, and before it reads the list.
    """
    with archive.open("rb") as file:
        end = zipfile._EndRecData(file)  # ty: ignore[missing-attribute]
    if end is None:
        raise zipfile.BadZipFile("File is not a zip file")
    return end[5]


async def is_empty(session: AsyncSession, library: Library) -> bool:
    for model in (Item, Collection, SavedSearch, Tag, Setting, DeletedObject):
        if await session.scalar(select(model).where(model.library_id == library.id).limit(1)):
            return False
    return True


async def clear_library(session: AsyncSession, library: Library) -> None:
    """Remove everything belonging to a library, link tables first.

    Public because deleting a group needs exactly this, plus the rows that only
    a group has -- see :func:`altero.services.groups.delete_group`.
    """
    duplicates.forget(library.id)
    await session.execute(delete(MergeUndo).where(MergeUndo.library_id == library.id))
    items = select(Item.id).where(Item.library_id == library.id)
    collections = select(Collection.id).where(Collection.library_id == library.id)

    await session.execute(delete(ItemTag).where(ItemTag.item_id.in_(items)))
    await session.execute(
        delete(CollectionItem).where(CollectionItem.collection_id.in_(collections))
    )
    # Before the collections themselves: a share names one by id, and a row left
    # pointing at a collection that no longer exists is a foreign key that fails
    # on the next backend that checks.
    await session.execute(delete(CollectionShare).where(CollectionShare.library_id == library.id))
    await session.execute(
        delete(CollectionRelation).where(CollectionRelation.collection_id.in_(collections))
    )
    await session.execute(delete(FullText).where(FullText.library_id == library.id))
    await session.execute(delete(ItemField).where(ItemField.item_id.in_(items)))
    await session.execute(delete(ItemCreator).where(ItemCreator.item_id.in_(items)))
    await session.execute(delete(ItemRelation).where(ItemRelation.item_id.in_(items)))
    # Before the items themselves, for the same reason as the shares above: an
    # upload that was authorized and never finished, and a download that was
    # permitted and never fetched, both name an item by id.
    await session.execute(delete(StorageUpload).where(StorageUpload.library_id == library.id))
    await session.execute(delete(StorageDownload).where(StorageDownload.library_id == library.id))
    # Children before parents, or the self-reference blocks the delete.
    await session.execute(
        delete(Item).where(Item.library_id == library.id, Item.parent_id.isnot(None))
    )
    await session.execute(delete(Item).where(Item.library_id == library.id))
    await session.execute(
        delete(SearchCondition).where(
            SearchCondition.search_id.in_(
                select(SavedSearch.id).where(SavedSearch.library_id == library.id)
            )
        )
    )
    await session.execute(delete(SavedSearch).where(SavedSearch.library_id == library.id))
    await session.execute(
        delete(Collection).where(
            Collection.library_id == library.id, Collection.parent_id.isnot(None)
        )
    )
    await session.execute(delete(Collection).where(Collection.library_id == library.id))
    await session.execute(delete(Tag).where(Tag.library_id == library.id))
    await session.execute(delete(Setting).where(Setting.library_id == library.id))
    await session.execute(delete(DeletedObject).where(DeletedObject.library_id == library.id))
    await session.flush()


async def import_library(
    session: AsyncSession,
    *,
    archive: Path,
    storage_root: Path,
    replace: bool = False,
    into: Library | None = None,
    file_limit: int | None = None,
    document_limit: int = DOCUMENT_LIMIT,
    documents_limit: int = DOCUMENTS_LIMIT,
    confirm: Callable[[], Awaitable[None]] | None = None,
) -> Library:
    """Restore an archive into the library it names, and return it.

    ``file_limit``, when given, holds every file the archive carries to that
    many bytes, each of its JSON documents to ``document_limit`` and all of
    them together to ``documents_limit``, by their uncompressed size: an
    archive uploaded from a browser is somebody else's file, and a few
    megabytes of it can inflate to fill the disk or the memory. The command
    line, restoring the operator's own archive, gives none.

    ``into`` overrides that: the archive is restored into the library the
    caller chose, whatever the manifest says. Keys and versions are per library,
    so nothing in the contents depends on which one it lands in -- and the
    browser needs it, because there the target is decided by who is signed in
    rather than by the file they uploaded. Without it, an archive naming
    somebody else's library would be restored over *that* library.

    ``confirm`` is called once the library is locked and before anything in it
    changes, and stops the restore by raising: an archive takes a while to
    arrive and to unpack, and whoever sent it may have lost the right to
    restore it meanwhile.

    The version counter comes from the archive either way. Restoring over a
    library that has since gone further therefore moves it backwards, and a
    client that synced past that point will not notice what changed underneath
    it; see "After recreating the database" in docs/administration.md.
    """
    stored: dict[str, int] = {}
    try:
        return await _restore(
            session,
            archive=archive,
            storage_root=storage_root,
            replace=replace,
            into=into,
            file_limit=file_limit,
            document_limit=document_limit,
            documents_limit=documents_limit,
            confirm=confirm,
            stored=stored,
        )
    except BaseException:
        # The files it brought into the store, which nothing references now
        # that it failed: an archive's records are found malformed only once
        # its files are stored, and a few hundred kilobytes of one left
        # hundreds of megabytes behind. Done here rather than awaited, as a
        # cancelled task should not have to wait for it.
        storage.discard_stored(storage_root, stored)
        raise


async def _restore(
    session: AsyncSession,
    *,
    archive: Path,
    storage_root: Path,
    replace: bool,
    into: Library | None,
    file_limit: int | None,
    document_limit: int,
    documents_limit: int,
    confirm: Callable[[], Awaitable[None]] | None,
    stored: dict[str, int],
) -> Library:
    """:func:`import_library`, recording in ``stored`` the files it brings into the store."""
    limited = file_limit is not None
    manifest = await asyncio.to_thread(
        read_manifest, archive, directory_limit=DIRECTORY_LIMIT if limited else None
    )
    await storelayout.ensure_current(session, storage_root)

    with await asyncio.to_thread(zipfile.ZipFile, archive) as bundle:
        if file_limit is not None:
            await asyncio.to_thread(_check_expansion, bundle)
            declared = (entry for entry in bundle.infolist() if entry.filename in DOCUMENTS)
            if sum(entry.file_size for entry in declared) > documents_limit:
                raise RequestTooLargeError("The archive's documents are too large together")
        documents = {}
        for name in DOCUMENTS:
            try:
                # The size the entry declares is the most zipfile will inflate
                # of it, so it can be judged before anything is read.
                if file_limit is not None and bundle.getinfo(name).file_size > document_limit:
                    raise RequestTooLargeError(f"The archive's {name} is too large")
                # Off the event loop: a large library's items take long enough
                # to parse to hold up every other request this process serves.
                records = await asyncio.to_thread(_read_document, bundle, name)
            except (KeyError, ValueError, *_DAMAGED) as error:
                raise InvalidInputError(
                    f"The archive is missing {name} or it is unreadable"
                ) from error
            if not isinstance(records, list) or not all(isinstance(row, dict) for row in records):
                raise InvalidInputError(f"The archive's {name} must be an array of objects")
            documents[name] = records

        described = manifest["library"]
        library = (
            into
            if into is not None
            else await _resolve(session, LibraryType(described["type"]), described["id"])
        )
        # Asked once before the files are stored, so a restore that will be
        # refused does not leave them behind, and again under the lock.
        if not replace and not await is_empty(session, library):
            raise _not_empty(library)

        item_records = documents["items.json"]
        # Before the lock, which on SQLite is the whole database's: storing
        # every carried file takes as long as they are large, and every other
        # account's sync would wait for it. They are stored by their content,
        # so storing them changes nothing any library sees until a row names
        # them. First, so that each file carried is known by the name its
        # content earns before any attachment is given one.
        carried = await _unpack_files(
            bundle,
            storage_root,
            wanted={name for record in item_records if (name := _file_name(record))},
            limit=file_limit,
            stored=stored,
        )

        library = await writes.lock_library(session, library)
        if confirm is not None:
            await confirm()

        if not await is_empty(session, library):
            if not replace:
                raise _not_empty(library)
            await clear_library(session, library)

        # A batch at a time rather than an object at a time: a library is tens
        # of thousands of items, and a flush each was most of a restore's time.
        # Items first and parents second: a child cannot name a row that does
        # not exist yet, and the archive stores parents by key.
        item_ids = await _insert_returning_ids(
            session,
            Item,
            [
                {
                    "library_id": library.id,
                    "key": record["key"],
                    "version": record["version"],
                    "item_type": record["itemType"],
                    "deleted": record["deleted"],
                    # Older archives predate the flag, so absence means false.
                    "in_publications": record.get("inPublications", False),
                    "sort_title": record["sortTitle"],
                    "sort_creator": record["sortCreator"],
                    "sort_date": record["sortDate"],
                    # Derived from it rather than carried, as archives predate it.
                    "sort_date_sql": itemdata.sort_date_sql(record["sortDate"]),
                    "date_added": _parse(record["dateAdded"]),
                    "date_modified": _parse(record["dateModified"]),
                    "server_date_modified": _parse(record["serverDateModified"]),
                    **_registered(record, carried),
                }
                for record in item_records
            ],
        )
        await _insert_all(
            session,
            ItemField,
            [
                {"item_id": item_ids[record["key"]], "field": f["field"], "value": f["value"]}
                for record in item_records
                for f in record["fields"]
            ],
        )
        await _insert_all(
            session,
            ItemCreator,
            [
                {
                    "item_id": item_ids[record["key"]],
                    "position": c["position"],
                    "creator_type": c["creatorType"],
                    "first_name": c["firstName"],
                    "last_name": c["lastName"],
                    "name": c["name"],
                }
                for record in item_records
                for c in record["creators"]
            ],
        )
        await _insert_all(
            session,
            ItemRelation,
            [
                {
                    "item_id": item_ids[record["key"]],
                    "predicate": r["predicate"],
                    "object": r["object"],
                }
                for record in item_records
                for r in record["relations"]
            ],
        )
        await _set_parents(
            session,
            Item,
            [
                (item_ids[record["key"]], item_ids[record["parent"]])
                for record in item_records
                if record["parent"]
            ],
        )

        collection_records = documents["collections.json"]
        collection_ids = await _insert_returning_ids(
            session,
            Collection,
            [
                {
                    "library_id": library.id,
                    "key": record["key"],
                    "version": record["version"],
                    "name": record["name"],
                    "deleted": record["deleted"],
                    "date_added": _parse(record["dateAdded"]),
                    "date_modified": _parse(record["dateModified"]),
                    "server_date_modified": _parse(record["serverDateModified"]),
                }
                for record in collection_records
            ],
        )
        await _insert_all(
            session,
            CollectionRelation,
            [
                {
                    "collection_id": collection_ids[record["key"]],
                    "predicate": r["predicate"],
                    "object": r["object"],
                }
                for record in collection_records
                # Older archives predate collection relations.
                for r in record.get("relations", [])
            ],
        )
        await _set_parents(
            session,
            Collection,
            [
                (collection_ids[key], collection_ids[parent])
                for key, parent in _without_loops(
                    {record["key"]: record["parent"] for record in collection_records}
                ).items()
            ],
        )
        # Archives from before issue #64 may file child notes or attachments
        # directly in collections. Keep their parents and data, but do not
        # restore memberships that Zotero Desktop cannot accept.
        top_level_keys = {record["key"] for record in item_records if not record["parent"]}
        await _insert_all(
            session,
            CollectionItem,
            [
                {"collection_id": collection_ids[record["key"]], "item_id": item_ids[item_key]}
                for record in collection_records
                for item_key in record["items"]
                if item_key in top_level_keys
            ],
        )

        for record in documents["searches.json"]:
            search = SavedSearch(
                library_id=library.id,
                key=record["key"],
                version=record["version"],
                name=record["name"],
                deleted=record["deleted"],
                date_added=_parse(record["dateAdded"]),
                date_modified=_parse(record["dateModified"]),
                server_date_modified=_parse(record["serverDateModified"]),
            )
            search.conditions = [
                SearchCondition(
                    position=c["position"],
                    condition=c["condition"],
                    operator=c["operator"],
                    value=c["value"],
                )
                for c in record["conditions"]
            ]
            _check_fits(SavedSearch, [{"key": search.key, "name": search.name}])
            _check_fits(
                SearchCondition,
                [{"condition": c.condition, "operator": c.operator} for c in search.conditions],
            )
            session.add(search)

        tag_records = documents["tags.json"]
        tag_ids = await _insert_returning_ids(
            session,
            Tag,
            [
                {
                    "library_id": library.id,
                    "key": record["key"],
                    "name": record["name"],
                    "type": record["type"],
                    "version": record["version"],
                    "date_added": _parse(record["dateAdded"]),
                    "date_modified": _parse(record["dateModified"]),
                    "server_date_modified": _parse(record["serverDateModified"]),
                }
                for record in tag_records
            ],
        )
        await _insert_all(
            session,
            ItemTag,
            [
                {"tag_id": tag_ids[record["key"]], "item_id": item_ids[item_key]}
                for record in tag_records
                for item_key in record["items"]
            ],
        )

        await _insert_all(
            session,
            Setting,
            [
                {
                    "library_id": library.id,
                    "name": record["name"],
                    "value": record["value"],
                    "version": record["version"],
                }
                for record in documents["settings.json"]
            ],
        )
        await _insert_all(
            session,
            FullText,
            [
                {
                    "library_id": library.id,
                    "item_id": item_ids[record["item"]],
                    "content": record["content"],
                    "version": record["version"],
                    "indexed_chars": record["indexedChars"],
                    "total_chars": record["totalChars"],
                    "indexed_pages": record["indexedPages"],
                    "total_pages": record["totalPages"],
                }
                for record in documents["fulltext.json"]
            ],
        )
        await _insert_all(
            session,
            DeletedObject,
            [
                {
                    "library_id": library.id,
                    "object_type": record["objectType"],
                    "key": record["key"],
                    "version": record["version"],
                    "deleted": _parse(record["deleted"]),
                }
                for record in documents["deleted.json"]
            ],
        )

        # Last, and the point of the exercise: the version clients remember.
        _check_fits(Library, [{"version": described["version"]}])
        library.version = described["version"]
        duplicates.forget(library.id)
        # The name belongs to the library rather than to what is in it. Taking
        # the archive's is right when a library is restored over itself, since
        # that is its own name coming back, and wrong when the caller chose the
        # target: a group's name also lives on its `Group` row, which no archive
        # carries, so adopting one would leave the two disagreeing.
        if into is None:
            _check_fits(Library, [{"name": manifest.get("name", library.name)}])
            library.name = manifest.get("name", library.name)

    await session.commit()
    return library


def _not_empty(library: Library) -> InvalidInputError:
    return InvalidInputError(
        f"Library {library.type.value}/{library.owner_id} is not empty; "
        "restoring would merge two libraries rather than replace one"
    )


def _file_name(record: dict[str, Any]) -> str | None:
    """Return the name an item record files its attachment's bytes under, if any.

    The archive's own record of it where it has one, and otherwise -- an older
    archive, or one `zoteroimport` built -- the digest the item claims.
    """
    if "registeredMd5" in record:
        return record["registeredMd5"]
    claimed = {f["field"]: f["value"] for f in record["fields"]}
    return (claimed.get("md5") or "").lower() or None


def _registered(record: dict[str, Any], carried: dict[str, tuple[str, bool]]) -> dict[str, Any]:
    """The file a restored attachment is given: one the archive itself carries.

    The archive's own record of it where it has one, and otherwise -- an older
    archive, or one `zoteroimport` built -- the digest the item claims. Either
    way only a file the archive brings along, and under the name its content
    earned on the way in: a digest the archive merely names, whose bytes
    another library put in the store, is not this library's to read, and bytes
    it carries under somebody else's digest do not become theirs.
    """
    name = _file_name(record)
    if name not in carried:
        return {"registered_md5": None, "registered_zip": False}
    digest, wrapped = carried[name]
    return {"registered_md5": digest, "registered_zip": record.get("registeredZip", wrapped)}


#: Rows sent to the database in one statement when a library is restored.
_BATCH = 1000


#: The largest value an ``INTEGER`` column holds on PostgreSQL. A library
#: version can pass it only on SQLite, and only through ``set-version`` before
#: that refused to.
MAX_INTEGER = 2**31 - 1


def _check_fits(model: type[Any], rows: list[dict[str, Any]]) -> None:
    """Refuse a value wider than the column it is restored into.

    SQLite stores such a value regardless, so an archive made from a SQLite
    instance can carry one that PostgreSQL rejects with an error naming
    neither object nor field. Refusing first names both; the restore is one
    transaction, so nothing of it is kept.
    """
    columns = model.__table__.columns
    limits = {
        column.key: column.type.length
        for column in columns
        if isinstance(column.type, String) and column.type.length
    }
    # `Integer` alone: `BigInteger` is a subclass, and wider.
    integers = [column.key for column in columns if type(column.type) is Integer]
    for row in rows:
        for name, limit in limits.items():
            value = row.get(name)
            if isinstance(value, str) and len(value) > limit:
                raise InvalidInputError(
                    f"The archive's {model.__tablename__}.{name} value "
                    f"\u2018{value[:50]}\u2026\u2019 is longer than the {limit} characters "
                    "this server stores. Shorten it in the original library and export again."
                )
        for name in integers:
            value = row.get(name)
            if isinstance(value, int) and not -(2**31) <= value <= MAX_INTEGER:
                raise InvalidInputError(
                    f"The archive's {model.__tablename__}.{name} value {value} is outside "
                    "the range this server stores."
                )


async def _insert_all(session: AsyncSession, model: type[Any], rows: list[dict[str, Any]]) -> None:
    """Insert ``rows`` into ``model``'s table a batch at a time."""
    _check_fits(model, rows)
    for start in range(0, len(rows), _BATCH):
        await session.execute(insert(model), rows[start : start + _BATCH])


async def _insert_returning_ids(
    session: AsyncSession, model: type[Any], rows: list[dict[str, Any]]
) -> dict[str, int]:
    """Insert ``rows`` and return the id each was given, by its key."""
    _check_fits(model, rows)
    ids: dict[str, int] = {}
    for start in range(0, len(rows), _BATCH):
        inserted = await session.execute(
            insert(model).returning(model.id, model.key), rows[start : start + _BATCH]
        )
        ids.update((key, row_id) for row_id, key in inserted)
    return ids


def _without_loops(parents: dict[str, str | None]) -> dict[str, str]:
    """Return which collection is in which, with every loop opened.

    An archive may hold collections that are each other's parent, from a
    library written before the API prevented it or from somebody's editor. None
    of them could be reached or synced, so one of each loop is put at the top
    level, as a move that would close a loop does.
    """
    kept = {key: parent for key, parent in parents.items() if parent}
    settled: set[str] = set()
    for key in parents:
        path: set[str] = set()
        above: str | None = key
        while above is not None and above not in settled and above not in path:
            path.add(above)
            above = kept.get(above)
        if above in path:
            del kept[above]
        settled |= path
    return kept


async def _set_parents(
    session: AsyncSession, model: type[Any], pairs: list[tuple[int, int]]
) -> None:
    """Point each child row at its parent, ``(child, parent)``, a batch at a time."""
    table = model.__table__
    statement = (
        update(table).where(table.c.id == bindparam("child")).values(parent_id=bindparam("parent"))
    )
    for start in range(0, len(pairs), _BATCH):
        await session.execute(
            statement,
            [{"child": child, "parent": parent} for child, parent in pairs[start : start + _BATCH]],
        )


def _check_expansion(bundle: zipfile.ZipFile) -> None:
    """Refuse an archive whose entries say they hold far more than they weigh.

    Asked of the directory before a byte is inflated; zipfile inflates no
    entry past the size it declares, so the declarations are what count. All
    of them together as well, or the floor alone let as many small entries as
    an archive holds each unpack to a megabyte.
    """
    entries = bundle.infolist()
    for entry in entries:
        allowed = max(EXPANSION_RATIO * entry.compress_size, EXPANSION_FLOOR)
        if entry.file_size > allowed:
            raise RequestTooLargeError(
                f"The archive's {entry.filename} expands to more than {allowed} bytes"
            )
    allowed = EXPANSION_RATIO * sum(entry.compress_size for entry in entries) + EXPANSION_FLOOR
    if sum(entry.file_size for entry in entries) > allowed:
        raise RequestTooLargeError(f"The archive expands to more than {allowed} bytes")


def _read_document(bundle: zipfile.ZipFile, name: str) -> Any:
    return json.loads(bundle.read(name))


async def _unpack_files(
    bundle: zipfile.ZipFile,
    storage_root: Path,
    *,
    wanted: set[str],
    limit: int | None = None,
    stored: dict[str, int] | None = None,
) -> dict[str, tuple[str, bool]]:
    """Put every file the archive carries for an item into the store, by its own digest.

    Only those ``wanted``, which some item record names: anything else would be
    stored for nothing and left behind with no attachment to collect it.

    Returns, for each name the archive files one under, the digest it is now
    stored as and whether it is a ZIP around the attachment's file. The bytes
    are not checked against the name: an archive from an earlier altero
    carries a snapshot under the digest of the file inside it, and a library
    read out of zotero.org keeps files whose digest disagrees with what the
    item claims, so a mismatch is the ordinary case rather than damage. They
    are stored by their content instead -- whole or not at all, a chunk at a
    time, as an upload is -- and one whose name is not its digest and that
    begins like a ZIP is such a wrapper, as the store used to tell them apart.
    """
    carried: dict[str, tuple[str, bool]] = {}
    for entry in bundle.namelist():
        if not entry.startswith(FILE_PREFIX):
            continue
        # A digest, and nothing that could climb out of the store: checked by
        # read_manifest before a single row was written.
        name = entry[len(FILE_PREFIX) :]
        if name not in wanted:
            continue
        if limit is not None and bundle.getinfo(entry).file_size > limit:
            raise RequestTooLargeError(f"A file in the archive is larger than {limit} bytes")
        try:
            with bundle.open(entry) as source:
                digest = await storage.store_by_content(storage_root, source, stored=stored)
        except _DAMAGED as error:
            # Nothing of it is kept: the store takes a file whole or not at all.
            raise InvalidInputError(f"The archive's {entry} is damaged") from error
        wrapped = digest != name and await asyncio.to_thread(
            storage.starts_like_zip, storage.file_path(storage_root, digest)
        )
        carried[name] = (digest, wrapped)
    return carried
