"""Exporting a library and restoring it somewhere else.

The assertion that matters is equality: everything a client can observe has to
survive the round trip, versions included. A restore that renumbers versions
looks successful and locks out every client that had synced against the
original -- see "After recreating the database" in docs/administration.md,
which exists because that failure was seen against a real client.

So rather than checking a handful of fields, these tests dump both libraries in
full and compare. A table added to the schema and forgotten here shows up as a
difference rather than as silence.
"""

import errno
import hashlib
import json
import sqlite3
import struct
import threading
import tracemalloc
import zipfile
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from sqlalchemy import Select, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from altero.db import Database
from altero.errors import InvalidInputError, NotFoundError, RequestTooLargeError
from altero.models import (
    Collection,
    CollectionItem,
    CollectionRelation,
    DeletedObject,
    FullText,
    Item,
    ItemField,
    ItemTag,
    Library,
    LibraryType,
    SavedSearch,
    Setting,
    Tag,
)
from altero.services import storage, storagestats, storelayout, transfer, writes
from altero.services.auth import get_library
from altero.settings import Settings
from tests.factories import (
    make_collection,
    make_item,
    make_search,
    make_user,
    tag_item,
)

SNAPSHOT = b"<html><body>The Brutalist Report</body></html>"


async def snapshot(session: AsyncSession, library: Library) -> dict[str, Any]:
    """Return everything about a library that a client could observe."""
    items = list(
        await session.scalars(select(Item).where(Item.library_id == library.id).order_by(Item.key))
    )
    by_id = {item.id: item.key for item in items}

    collections = list(
        await session.scalars(
            select(Collection).where(Collection.library_id == library.id).order_by(Collection.key)
        )
    )
    collection_ids = {collection.id: collection.key for collection in collections}

    searches = list(
        await session.scalars(
            select(SavedSearch)
            .where(SavedSearch.library_id == library.id)
            .order_by(SavedSearch.key)
        )
    )
    tags = list(
        await session.scalars(select(Tag).where(Tag.library_id == library.id).order_by(Tag.name))
    )
    tag_ids = {tag.id: tag.name for tag in tags}

    memberships = list(
        await session.scalars(
            select(CollectionItem).where(CollectionItem.collection_id.in_(collection_ids))
        )
    )
    item_tags = list(await session.scalars(select(ItemTag).where(ItemTag.tag_id.in_(tag_ids))))

    return {
        "library": {"version": library.version, "name": library.name},
        "items": [
            {
                "key": item.key,
                "version": item.version,
                "itemType": item.item_type,
                "parent": by_id.get(item.parent_id) if item.parent_id else None,
                "deleted": item.deleted,
                "inPublications": item.in_publications,
                "sort": [item.sort_title, item.sort_creator, item.sort_date],
                "dateAdded": item.date_added.isoformat(),
                "dateModified": item.date_modified.isoformat(),
                "serverDateModified": item.server_date_modified.isoformat(),
                "fields": sorted((f.field, f.value) for f in item.fields),
                "creators": [
                    (c.position, c.creator_type, c.first_name, c.last_name, c.name)
                    for c in sorted(item.creators, key=lambda c: c.position)
                ],
                "relations": sorted((r.predicate, r.object) for r in item.relations),
            }
            for item in items
        ],
        "collections": [
            {
                "key": collection.key,
                "version": collection.version,
                "name": collection.name,
                "parent": collection_ids.get(collection.parent_id)
                if collection.parent_id
                else None,
                "deleted": collection.deleted,
                "relations": sorted((r.predicate, r.object) for r in collection.relations),
            }
            for collection in collections
        ],
        "membership": sorted(
            (collection_ids[m.collection_id], by_id[m.item_id]) for m in memberships
        ),
        "searches": [
            {
                "key": search.key,
                "version": search.version,
                "name": search.name,
                "deleted": search.deleted,
                "conditions": [
                    (c.position, c.condition, c.operator, c.value)
                    for c in sorted(search.conditions, key=lambda c: c.position)
                ],
            }
            for search in searches
        ],
        "tags": [
            {"key": tag.key, "name": tag.name, "type": tag.type, "version": tag.version}
            for tag in tags
        ],
        "itemTags": sorted((tag_ids[it.tag_id], by_id[it.item_id]) for it in item_tags),
        "settings": sorted(
            (setting.name, setting.value, setting.version)
            for setting in await session.scalars(
                select(Setting).where(Setting.library_id == library.id)
            )
        ),
        "fulltext": sorted(
            (by_id[text.item_id], text.content, text.version, text.indexed_chars, text.total_chars)
            for text in await session.scalars(
                select(FullText).where(FullText.library_id == library.id)
            )
        ),
        "deleted": sorted(
            (record.object_type, record.key, record.version)
            for record in await session.scalars(
                select(DeletedObject).where(DeletedObject.library_id == library.id)
            )
        ),
    }


async def populate(session: AsyncSession, library: Library, storage_root: Path) -> None:
    """Fill a library with one of everything that has to survive a round trip."""
    library.version = 37
    parent = await make_item(
        session,
        library,
        key="Z2JFGHNV",
        item_type="webpage",
        version=11,
        in_publications=True,
        fields={"title": "The Brutalist Report", "url": "https://brutalist.report/"},
        creators=[("author", "Erich", "Seifert")],
    )
    attachment = await make_item(
        session,
        library,
        key="BG92XXQJ",
        item_type="attachment",
        version=12,
        parent=parent,
        fields={
            "title": "Snapshot",
            "linkMode": "imported_url",
            "contentType": "text/html",
            "filename": "brutalist.report.html",
            "md5": storage.file_digest(SNAPSHOT),
        },
    )
    trashed = await make_item(session, library, key="TRASHED1", version=13, deleted=True)

    collection = await make_collection(
        session, library, key="COLLECT1", name="Reading", version=14, items=[parent]
    )
    collection.relations = [
        CollectionRelation(
            predicate="owl:sameAs", object="http://zotero.org/users/9/collections/AAAA2345"
        )
    ]
    await make_collection(
        session,
        library,
        key="COLLECT2",
        name="Nested",
        version=15,
        parent=collection,
        deleted=True,
    )
    await make_search(
        session,
        library,
        key="SEARCH01",
        name="Recent",
        version=16,
        conditions=[("title", "contains", "Brutalist")],
        deleted=True,
    )
    await tag_item(session, library, parent, "news", tag_type=0, version=17)
    await tag_item(session, library, trashed, "automatic", tag_type=1, version=18)

    session.add(
        Setting(library_id=library.id, name="tagColors", value='[{"name":"x"}]', version=19)
    )
    session.add(
        FullText(
            item_id=attachment.id,
            library_id=library.id,
            content="The Brutalist Report",
            version=20,
            indexed_chars=20,
            total_chars=20,
        )
    )
    session.add(
        DeletedObject(library_id=library.id, object_type="item", key="GONEGONE", version=21)
    )
    await session.commit()

    path = storage.file_path(storage_root, storage.file_digest(SNAPSHOT))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(SNAPSHOT)


@pytest.fixture
async def target(tmp_path: Path) -> AsyncIterator[tuple[AsyncSession, Path]]:
    """A second, empty instance to restore into."""
    database = Database(Settings(database_url=f"sqlite+aiosqlite:///{tmp_path / 'target.sqlite'}"))
    await database.create_all()
    async with database.session_factory() as session:
        yield session, tmp_path / "target-storage"
    await database.dispose()


class TestAnUploadedArchiveIsBounded:
    """An archive from a browser is somebody else's file.

    A few megabytes of it could inflate past the disk or the memory: a JSON
    document of deflated whitespace, or a carried file of deflated zeros. And
    every ``files/`` entry was stored, wanted or not, where nothing would ever
    collect it.
    """

    async def exported(self, session: AsyncSession, tmp_path: Path) -> Path:
        await make_user(session, user_id=1, username="octocat")
        library = await get_library(session, LibraryType.USER, 1)
        await populate(session, library, tmp_path / "storage")
        return await transfer.export_library(
            session,
            library_type=LibraryType.USER,
            owner_id=1,
            storage_root=tmp_path / "storage",
            destination=tmp_path / "library.zip",
        )

    async def test_a_carried_file_past_the_limit_is_refused(
        self, session: AsyncSession, tmp_path: Path, target: tuple[AsyncSession, Path]
    ) -> None:
        archive = await self.exported(session, tmp_path)
        target_session, target_storage = target
        await make_user(target_session, user_id=1, username="octocat")

        with pytest.raises(RequestTooLargeError):
            await transfer.import_library(
                target_session, archive=archive, storage_root=target_storage, file_limit=1
            )

    async def test_a_document_past_the_limit_is_refused(
        self,
        session: AsyncSession,
        tmp_path: Path,
        target: tuple[AsyncSession, Path],
    ) -> None:
        archive = await self.exported(session, tmp_path)
        target_session, target_storage = target
        await make_user(target_session, user_id=1, username="octocat")

        with pytest.raises(RequestTooLargeError, match="too large"):
            await transfer.import_library(
                target_session,
                archive=archive,
                storage_root=target_storage,
                file_limit=10**9,
                document_limit=10,
            )

    async def test_a_large_manifest_is_refused_unread(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        archive = tmp_path / "manifest.zip"
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
            bundle.writestr("manifest.json", b" " * (transfer.MANIFEST_LIMIT + 1) + b"{}")

        def parsed(*arguments: object) -> None:
            raise AssertionError("the manifest was parsed")

        monkeypatch.setattr(transfer.json, "loads", parsed)
        with pytest.raises(InvalidInputError, match="manifest is too large"):
            transfer.read_manifest(archive)

    async def test_an_archive_of_too_many_entries_is_refused_before_they_are_read(
        self, session: AsyncSession, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Each empty entry is a hundred bytes of archive and an object in memory."""
        archive = await self.exported(session, tmp_path)
        size = transfer._directory_size(archive)
        transfer.read_manifest(archive, directory_limit=size)

        def read(*_args: object) -> None:
            raise AssertionError("the entries were read")

        monkeypatch.setattr(transfer.zipfile, "ZipFile", read)
        with pytest.raises(RequestTooLargeError, match="too many files"):
            transfer.read_manifest(archive, directory_limit=size - 1)

    async def test_text_is_written_as_it_is(self, session: AsyncSession, tmp_path: Path) -> None:
        """Escaped, a Chinese text took twice its size, up to the restore's limit."""
        await make_user(session, user_id=7, username="reader")
        library = await get_library(session, LibraryType.USER, 7)
        await make_item(session, library, key="CHIN2345", fields={"title": "紅樓夢"})
        archive = await transfer.export_library(
            session,
            library_type=LibraryType.USER,
            owner_id=7,
            storage_root=tmp_path / "storage",
            destination=tmp_path / "chinese.zip",
        )

        with zipfile.ZipFile(archive) as bundle:
            assert "紅樓夢".encode() in bundle.read("items.json")

    async def test_an_archive_that_expands_too_far_is_refused(
        self,
        session: AsyncSession,
        tmp_path: Path,
        target: tuple[AsyncSession, Path],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Deflated zeros or whitespace are what a bomb is made of; real
        libraries -- PDFs and compressed JSON -- expand a little."""
        archive = await self.exported(session, tmp_path)
        zeros = bytes(4 * 1024 * 1024)
        digest = hashlib.md5(zeros, usedforsecurity=False).hexdigest()
        with zipfile.ZipFile(archive, "a", zipfile.ZIP_DEFLATED) as bundle:
            bundle.writestr(f"files/{digest}", zeros)
        monkeypatch.setattr(transfer, "EXPANSION_FLOOR", 0)
        target_session, target_storage = target
        await make_user(target_session, user_id=1, username="octocat")

        with pytest.raises(RequestTooLargeError, match="expands to more than"):
            await transfer.import_library(
                target_session, archive=archive, storage_root=target_storage, file_limit=10**9
            )
        # The operator's own archive, restored from the command line, is not.
        await transfer.import_library(target_session, archive=archive, storage_root=target_storage)

    async def test_many_entries_inside_the_floor_are_refused_together(
        self, session: AsyncSession, tmp_path: Path, target: tuple[AsyncSession, Path]
    ) -> None:
        """Each under the floor, so each passed on its own: a few kilobytes
        each, unpacked to a megabyte each, as many times as the archive held."""
        archive = await self.exported(session, tmp_path)
        with zipfile.ZipFile(archive, "a", zipfile.ZIP_DEFLATED) as bundle:
            for number in range(5):
                zeros = bytes(transfer.EXPANSION_FLOOR - number)
                digest = hashlib.md5(zeros, usedforsecurity=False).hexdigest()
                bundle.writestr(f"files/{digest}", zeros)
        target_session, target_storage = target
        await make_user(target_session, user_id=1, username="octocat")

        with pytest.raises(RequestTooLargeError, match="expands to more than"):
            await transfer.import_library(
                target_session, archive=archive, storage_root=target_storage, file_limit=10**9
            )

    async def test_documents_past_their_limit_together_are_refused(
        self,
        session: AsyncSession,
        tmp_path: Path,
        target: tuple[AsyncSession, Path],
    ) -> None:
        """Each document is parsed and held at once, at many times its size."""
        archive = await self.exported(session, tmp_path)
        with zipfile.ZipFile(archive) as bundle:
            largest = max(bundle.getinfo(name).file_size for name in transfer.DOCUMENTS)
        target_session, target_storage = target
        await make_user(target_session, user_id=1, username="octocat")

        with pytest.raises(RequestTooLargeError, match="too large"):
            await transfer.import_library(
                target_session,
                archive=archive,
                storage_root=target_storage,
                file_limit=10**9,
                documents_limit=largest + 1,
            )

    async def test_a_damaged_carried_file_is_refused(
        self, session: AsyncSession, tmp_path: Path, target: tuple[AsyncSession, Path]
    ) -> None:
        archive = await self.exported(session, tmp_path)
        with zipfile.ZipFile(archive) as bundle:
            entry = next(info for info in bundle.infolist() if info.filename.startswith("files/"))
        with archive.open("r+b") as raw:
            # Past the local header, into the entry's bytes.
            raw.seek(entry.header_offset + 26)
            name_length, extra_length = struct.unpack("<HH", raw.read(4))
            raw.seek(entry.header_offset + 30 + name_length + extra_length)
            first = raw.read(1)
            raw.seek(-1, 1)
            raw.write(bytes([first[0] ^ 0xFF]))
        target_session, target_storage = target
        await make_user(target_session, user_id=1, username="octocat")

        with pytest.raises(InvalidInputError, match="damaged"):
            await transfer.import_library(
                target_session, archive=archive, storage_root=target_storage, file_limit=10**9
            )

    async def test_a_file_no_item_names_is_not_stored(
        self, session: AsyncSession, tmp_path: Path, target: tuple[AsyncSession, Path]
    ) -> None:
        archive = await self.exported(session, tmp_path)
        stray = b"carried for nobody"
        digest = hashlib.md5(stray, usedforsecurity=False).hexdigest()
        with zipfile.ZipFile(archive, "a") as bundle:
            bundle.writestr(f"files/{digest}", stray)
        target_session, target_storage = target
        await make_user(target_session, user_id=1, username="octocat")

        await transfer.import_library(target_session, archive=archive, storage_root=target_storage)

        assert not storage.file_path(target_storage, digest).exists()


def _writable(database: Path) -> bool:
    """Whether another writer could take SQLite's write lock right now."""
    connection = sqlite3.connect(database, timeout=0)
    try:
        connection.execute("BEGIN IMMEDIATE")
        connection.rollback()
        return True
    except sqlite3.OperationalError:
        return False
    finally:
        connection.close()


class TestTheFilesAreCopiedWithoutTheLock:
    """On SQLite the library lock is the database's write lock.

    Holding it while every attached file was copied made each other account's
    sync wait, and then fail with 503, for as long as an export or a restore
    took.
    """

    async def test_an_export_writes_its_archive_with_writers_free(
        self, session: AsyncSession, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        await make_user(session, user_id=1, username="octocat")
        library = await get_library(session, LibraryType.USER, 1)
        await populate(session, library, tmp_path / "storage")
        seen: list[bool] = []

        def watching(write: Any) -> Any:
            def watched(*args: Any) -> None:
                seen.append(_writable(tmp_path / "test.sqlite"))
                write(*args)

            return watched

        monkeypatch.setattr(transfer, "_write_records", watching(transfer._write_records))
        monkeypatch.setattr(transfer, "_write_files", watching(transfer._write_files))
        await transfer.export_library(
            session,
            library_type=LibraryType.USER,
            owner_id=1,
            storage_root=tmp_path / "storage",
            destination=tmp_path / "library.zip",
        )

        assert len(seen) > 2
        assert all(seen)

    async def test_the_documents_are_built_off_the_event_loop(
        self, session: AsyncSession, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Seconds for a large library, in which nobody else was answered."""
        await make_user(session, user_id=1, username="octocat")
        library = await get_library(session, LibraryType.USER, 1)
        await make_item(session, library)
        threads: list[int] = []
        build = transfer._item_record

        def noting(*args: Any) -> dict[str, Any]:
            threads.append(threading.get_ident())
            return build(*args)

        monkeypatch.setattr(transfer, "_item_record", noting)
        await transfer.export_library(
            session,
            library_type=LibraryType.USER,
            owner_id=1,
            storage_root=tmp_path / "storage",
            destination=tmp_path / "library.zip",
        )

        assert len(threads) == 1
        assert threads != [threading.get_ident()]

    async def test_an_export_holds_a_few_records_at_a_time(
        self, session: AsyncSession, tmp_path: Path
    ) -> None:
        """Every row, every document and the JSON of each were held at once: a
        library with 200 MB of indexed text took 750 MB of memory to export."""
        await make_user(session, user_id=1, username="octocat")
        library = await get_library(session, LibraryType.USER, 1)
        for number in range(60):
            item = await make_item(session, library, item_type="attachment")
            session.add(
                FullText(
                    item_id=item.id, library_id=library.id, content=f"{number} " + "x" * 400_000
                )
            )
        await session.commit()
        session.expunge_all()

        tracemalloc.start()
        try:
            await transfer.export_library(
                session,
                library_type=LibraryType.USER,
                owner_id=1,
                storage_root=tmp_path / "storage",
                destination=tmp_path / "library.zip",
            )
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()

        with zipfile.ZipFile(tmp_path / "library.zip") as bundle:
            texts = json.loads(bundle.read("fulltext.json"))
        assert len({text["content"] for text in texts}) == 60
        assert peak < 20_000_000

    async def test_an_export_reads_the_library_with_writers_free(
        self, app: FastAPI, session: AsyncSession, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """And still reads it as of one moment: a write committed while it reads
        is not in the archive, neither half of it."""
        await make_user(session, user_id=1, username="octocat")
        library = await get_library(session, LibraryType.USER, 1)
        item = await make_item(session, library, fields={"title": "old"}, version=0)
        session.add(Setting(library_id=library.id, name="marker", value='"old"', version=0))
        await session.commit()
        item_id, library_id = item.id, library.id

        async def change() -> None:
            async with app.state.database.session_factory() as writer:
                locked = await writer.get(Library, library_id)
                assert locked is not None
                locked = await writes.lock_library(writer, locked)
                version = await writes.bump_library_version(writer, locked)
                await writer.execute(
                    update(ItemField).where(ItemField.item_id == item_id).values(value="new")
                )
                await writer.execute(update(Item).where(Item.id == item_id).values(version=version))
                await writer.execute(
                    update(Setting).where(Setting.library_id == library_id).values(value='"new"')
                )
                await writer.commit()

        seen: list[bool] = []
        stream = AsyncSession.stream_scalars

        async def written_meanwhile(
            self: AsyncSession, statement: Any, *args: Any, **named: Any
        ) -> Any:
            rows = await stream(self, statement, *args, **named)
            reading = isinstance(statement, Select) and self is not session
            if not seen and reading and statement.column_descriptions[0].get("expr") is Item:
                seen.append(_writable(tmp_path / "test.sqlite"))
                if seen[0]:
                    await change()
            return rows

        monkeypatch.setattr(AsyncSession, "stream_scalars", written_meanwhile)
        archive = await transfer.export_library(
            session,
            library_type=LibraryType.USER,
            owner_id=1,
            storage_root=tmp_path / "storage",
            destination=tmp_path / "library.zip",
        )
        monkeypatch.undo()

        assert seen == [True]
        with zipfile.ZipFile(archive) as bundle:
            [exported] = json.loads(bundle.read("items.json"))
            [setting] = json.loads(bundle.read("settings.json"))
            manifest = json.loads(bundle.read("manifest.json"))
        assert (exported["fields"][0]["value"], exported["version"]) == ("old", 0)
        assert setting["value"] == '"old"'
        assert manifest["library"]["version"] == 0
        async with app.state.database.session_factory() as reader:
            assert await reader.scalar(select(Library.version).where(Library.id == library_id)) == 1

    async def test_a_restore_stores_its_files_with_writers_free(
        self,
        session: AsyncSession,
        tmp_path: Path,
        target: tuple[AsyncSession, Path],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        await make_user(session, user_id=1, username="octocat")
        library = await get_library(session, LibraryType.USER, 1)
        await populate(session, library, tmp_path / "storage")
        archive = await transfer.export_library(
            session,
            library_type=LibraryType.USER,
            owner_id=1,
            storage_root=tmp_path / "storage",
            destination=tmp_path / "library.zip",
        )
        target_session, target_storage = target
        await make_user(target_session, user_id=1, username="octocat")
        seen: list[bool] = []
        store = storage.store_by_content

        async def watched(root: Path, source: Any, **named: Any) -> str:
            seen.append(_writable(tmp_path / "target.sqlite"))
            return await store(root, source, **named)

        monkeypatch.setattr(storage, "store_by_content", watched)
        await transfer.import_library(target_session, archive=archive, storage_root=target_storage)

        assert seen
        assert all(seen)


class TestValuesTooWideForTheTarget:
    """SQLite stores over-long values, and PostgreSQL then failed to restore them.

    The refusal names the value instead, and leaves the target as it was.
    """

    @pytest.mark.parametrize(
        ("plant", "where"),
        [
            ("tag", "tags.name"),
            ("search", "searches.name"),
        ],
    )
    async def test_the_restore_is_refused_and_nothing_is_kept(
        self,
        session: AsyncSession,
        tmp_path: Path,
        target: tuple[AsyncSession, Path],
        plant: str,
        where: str,
    ) -> None:
        long = "Ä" * 256
        await make_user(session)
        library = await get_library(session, LibraryType.USER, 1)
        item = await make_item(session, library, key="BOOK2345")
        if plant == "tag":
            await tag_item(session, library, item, long)
        else:
            await make_search(session, library, name=long)
        archive = await transfer.export_library(
            session,
            library_type=LibraryType.USER,
            owner_id=1,
            storage_root=tmp_path / "source",
            destination=tmp_path / "long.zip",
        )
        target_session, target_storage = target
        await make_user(target_session)
        kept = await get_library(target_session, LibraryType.USER, 1)
        await make_item(target_session, kept, key="KEPT2345")

        with pytest.raises(InvalidInputError, match=rf"{where} value \u2018{'Ä' * 50}"):
            await transfer.import_library(
                target_session, archive=archive, storage_root=target_storage, replace=True
            )
        await target_session.rollback()

        keys = await target_session.scalars(select(Item.key))
        assert list(keys) == ["KEPT2345"]

    async def test_a_version_too_high_is_refused(
        self,
        session: AsyncSession,
        tmp_path: Path,
        target: tuple[AsyncSession, Path],
    ) -> None:
        """Raised on SQLite past what PostgreSQL stores, before that was refused."""
        await make_user(session)
        library = await get_library(session, LibraryType.USER, 1)
        await make_item(session, library, key="BOOK2345", version=2**31)
        library.version = 2**31
        await session.commit()
        archive = await transfer.export_library(
            session,
            library_type=LibraryType.USER,
            owner_id=1,
            storage_root=tmp_path / "source",
            destination=tmp_path / "high.zip",
        )
        target_session, target_storage = target
        await make_user(target_session)

        with pytest.raises(InvalidInputError, match=r"items\.version value 2147483648"):
            await transfer.import_library(
                target_session, archive=archive, storage_root=target_storage
            )


class TestRoundTrip:
    async def test_old_archives_do_not_restore_child_collection_memberships(
        self,
        session: AsyncSession,
        tmp_path: Path,
        target: tuple[AsyncSession, Path],
    ) -> None:
        await make_user(session)
        library = await get_library(session, LibraryType.USER, 1)
        parent = await make_item(session, library, key="PARENT23")
        child = await make_item(session, library, key="CHILD234", item_type="note", parent=parent)
        # Reproduce an archive from an affected server, before the repair.
        await make_collection(session, library, key="CCCC2345", items=[parent, child])
        archive = await transfer.export_library(
            session,
            library_type=LibraryType.USER,
            owner_id=1,
            storage_root=tmp_path / "source",
            destination=tmp_path / "old.zip",
        )
        target_session, target_storage = target
        await make_user(target_session)

        restored = await transfer.import_library(
            target_session,
            archive=archive,
            storage_root=target_storage,
        )

        state = await snapshot(target_session, restored)
        assert state["membership"] == [("CCCC2345", "PARENT23")]
        restored_child = next(item for item in state["items"] if item["key"] == "CHILD234")
        assert restored_child["parent"] == "PARENT23"

    async def test_a_restored_library_is_the_one_that_was_exported(
        self,
        session: AsyncSession,
        tmp_path: Path,
        target: tuple[AsyncSession, Path],
    ) -> None:
        source_storage = tmp_path / "source-storage"
        await make_user(session, user_id=1, username="octocat")
        library = await get_library(session, LibraryType.USER, 1)
        await populate(session, library, source_storage)
        before = await snapshot(session, library)

        archive = await transfer.export_library(
            session,
            library_type=LibraryType.USER,
            owner_id=1,
            storage_root=source_storage,
            destination=tmp_path / "library.zip",
        )

        target_session, target_storage = target
        await make_user(target_session, user_id=1, username="octocat")
        restored = await transfer.import_library(
            target_session, archive=archive, storage_root=target_storage
        )

        assert await snapshot(target_session, restored) == before

    async def test_the_attachment_bytes_come_with_it(
        self,
        session: AsyncSession,
        tmp_path: Path,
        target: tuple[AsyncSession, Path],
    ) -> None:
        # A restore that carries the metadata but not the files leaves every
        # attachment pointing at nothing.
        source_storage = tmp_path / "source-storage"
        await make_user(session, user_id=1, username="octocat")
        library = await get_library(session, LibraryType.USER, 1)
        await populate(session, library, source_storage)

        archive = await transfer.export_library(
            session,
            library_type=LibraryType.USER,
            owner_id=1,
            storage_root=source_storage,
            destination=tmp_path / "library.zip",
        )

        target_session, target_storage = target
        await make_user(target_session, user_id=1, username="octocat")
        await transfer.import_library(target_session, archive=archive, storage_root=target_storage)

        stored = storage.file_path(target_storage, storage.file_digest(SNAPSHOT))
        assert stored.read_bytes() == SNAPSHOT

    async def test_the_library_version_survives(
        self,
        session: AsyncSession,
        tmp_path: Path,
        target: tuple[AsyncSession, Path],
    ) -> None:
        """The whole reason this has to be exact.

        A library restored at version 0 while its clients remember 37 cannot be
        synced or reset out of; the client refuses to move its own version
        backwards in either direction.
        """
        await make_user(session, user_id=1, username="octocat")
        library = await get_library(session, LibraryType.USER, 1)
        await populate(session, library, tmp_path / "source-storage")

        archive = await transfer.export_library(
            session,
            library_type=LibraryType.USER,
            owner_id=1,
            storage_root=tmp_path / "source-storage",
            destination=tmp_path / "library.zip",
        )

        target_session, target_storage = target
        await make_user(target_session, user_id=1, username="octocat")
        restored = await transfer.import_library(
            target_session, archive=archive, storage_root=target_storage
        )

        assert restored.version == 37


class TestTheCostOfARestore:
    async def _restore(self, tmp_path: Path, count: int) -> int:
        """Export a library of ``count`` items, restore it elsewhere, and count the statements."""
        from sqlalchemy import event

        source = Database(Settings(database_url=f"sqlite+aiosqlite:///{tmp_path}/s{count}.sqlite"))
        target = Database(Settings(database_url=f"sqlite+aiosqlite:///{tmp_path}/t{count}.sqlite"))
        for database in (source, target):
            await database.create_all()
        async with source.session_factory() as session:
            await make_user(session, user_id=1, username="octocat")
            library = await get_library(session, LibraryType.USER, 1)
            items = []
            for index in range(count):
                item = await make_item(
                    session,
                    library,
                    fields={"title": f"Item {index}"},
                    creators=[("author", "A", "B")],
                )
                await make_item(
                    session, library, item_type="note", parent=item, fields={"note": "n"}
                )
                await tag_item(session, library, item, f"tag {index}")
                items.append(item)
            await make_collection(session, library, items=items)
            archive = await transfer.export_library(
                session,
                library_type=LibraryType.USER,
                owner_id=1,
                storage_root=tmp_path / "storage",
                destination=tmp_path / f"library{count}.zip",
            )

        statements: list[str] = []
        event.listen(
            target.engine.sync_engine,
            "before_cursor_execute",
            lambda _c, _cur, statement, *_rest: statements.append(statement),
        )
        async with target.session_factory() as session:
            await make_user(session, user_id=1, username="octocat")
            # Once per store rather than per restore, so not what is measured.
            await storelayout.ensure_current(session, tmp_path / "target-storage")
            statements.clear()
            restored = await transfer.import_library(
                session, archive=archive, storage_root=tmp_path / "target-storage"
            )
            snapshot_of = await snapshot(session, restored)
        assert len(snapshot_of["items"]) == 2 * count
        await source.dispose()
        await target.dispose()
        return len(statements)

    async def test_more_items_cost_no_more_statements(self, tmp_path: Path) -> None:
        """Rows go in a batch at a time, not an item at a time."""
        assert await self._restore(tmp_path, 25) == await self._restore(tmp_path, 5)


class TestRestoringFiles:
    """A restore writes bytes into the store, so it writes them the same way.

    One writer, so a library coming back gets what an upload gets: a file
    under its digest is whole or is not there.
    """

    async def make_archive(self, session: AsyncSession, tmp_path: Path) -> Path:
        await make_user(session, user_id=1, username="octocat")
        library = await get_library(session, LibraryType.USER, 1)
        await populate(session, library, tmp_path / "source-storage")
        return await transfer.export_library(
            session,
            library_type=LibraryType.USER,
            owner_id=1,
            storage_root=tmp_path / "source-storage",
            destination=tmp_path / "library.zip",
        )

    async def test_a_restore_that_fails_part_way_leaves_no_partial_file(
        self,
        session: AsyncSession,
        tmp_path: Path,
        target: tuple[AsyncSession, Path],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        archive = await self.make_archive(session, tmp_path)
        target_session, target_storage = target
        await make_user(target_session, user_id=1, username="octocat")
        await storelayout.ensure_current(target_session, target_storage)

        def refuse(*arguments: object) -> None:
            raise OSError(errno.EIO, "Input/output error")

        monkeypatch.setattr(storage.os, "replace", refuse)

        with pytest.raises(OSError, match="Input/output error"):
            await transfer.import_library(
                target_session, archive=archive, storage_root=target_storage
            )

        layout = {storelayout.MARKER, storelayout.LOCK}
        left = [path for path in target_storage.rglob("*") if path.is_file()]
        assert [path for path in left if path.name not in layout] == []

    @staticmethod
    def break_a_record(archive: Path, name: str) -> None:
        """Rewrite ``archive`` with ``name``'s first record missing its key."""
        with zipfile.ZipFile(archive) as bundle:
            entries = {entry: bundle.read(entry) for entry in bundle.namelist()}
        records = json.loads(entries[name])
        del records[0]["key"]
        entries[name] = json.dumps(records).encode()
        with zipfile.ZipFile(archive, "w") as bundle:
            for entry, body in entries.items():
                bundle.writestr(entry, body)

    async def test_collections_in_a_loop_are_opened(
        self, session: AsyncSession, tmp_path: Path, target: tuple[AsyncSession, Path]
    ) -> None:
        """None of them could be reached or synced, and moving another
        collection into one never ended."""
        await make_user(session, user_id=1, username="octocat")
        library = await get_library(session, LibraryType.USER, 1)
        first = await make_collection(session, library, name="First")
        second = await make_collection(session, library, name="Second", parent=first)
        inside = await make_collection(session, library, name="Inside", parent=second)
        first.parent_id = second.id
        await session.commit()
        archive = await transfer.export_library(
            session,
            library_type=LibraryType.USER,
            owner_id=1,
            storage_root=tmp_path / "storage",
            destination=tmp_path / "library.zip",
        )
        target_session, target_storage = target
        await make_user(target_session, user_id=1, username="octocat")

        await transfer.import_library(target_session, archive=archive, storage_root=target_storage)

        rows = {row.key: row for row in await target_session.scalars(select(Collection))}
        loop = rows[first.key], rows[second.key]
        assert [row.parent_id for row in loop].count(None) == 1
        assert rows[inside.key].parent_id == rows[second.key].id

    async def test_a_restore_that_fails_takes_the_files_it_brought(
        self, session: AsyncSession, tmp_path: Path, target: tuple[AsyncSession, Path]
    ) -> None:
        """Stored before the records were read, they were left behind with
        nothing to reference them: a few hundred kilobytes of archive left
        hundreds of megabytes."""
        archive = await self.make_archive(session, tmp_path)
        self.break_a_record(archive, "collections.json")
        target_session, target_storage = target
        await make_user(target_session, user_id=1, username="octocat")

        with pytest.raises(KeyError):
            await transfer.import_library(
                target_session, archive=archive, storage_root=target_storage
            )

        assert storagestats.scan_store(target_storage) == {}
        assert not list(target_storage.rglob(f"{storage.STAGING_PREFIX}*"))

    async def test_a_restore_that_fails_keeps_files_it_found_there(
        self, session: AsyncSession, tmp_path: Path, target: tuple[AsyncSession, Path]
    ) -> None:
        archive = await self.make_archive(session, tmp_path)
        self.break_a_record(archive, "collections.json")
        target_session, target_storage = target
        await make_user(target_session, user_id=1, username="octocat")
        await storelayout.ensure_current(target_session, target_storage)
        digest = storage.file_digest(SNAPSHOT)
        storage.store_file(target_storage, digest, SNAPSHOT)

        with pytest.raises(KeyError):
            await transfer.import_library(
                target_session, archive=archive, storage_root=target_storage
            )

        assert storage.file_path(target_storage, digest).read_bytes() == SNAPSHOT

    def test_a_file_reused_since_it_was_stored_is_kept(self, tmp_path: Path) -> None:
        """Another upload of the same bytes, meanwhile, touched it to keep it."""
        root = tmp_path / "store"
        digest = storage.file_digest(SNAPSHOT)
        storage.store_file(root, digest, SNAPSHOT)
        path = storage.file_path(root, digest)

        storage.discard_stored(root, {digest: path.stat().st_mtime_ns - 1})

        assert path.read_bytes() == SNAPSHOT
        assert not list(root.rglob(f"{storage.STAGING_PREFIX}*"))

    async def test_a_restored_file_is_kept_even_when_its_digest_disagrees(
        self,
        session: AsyncSession,
        tmp_path: Path,
        target: tuple[AsyncSession, Path],
    ) -> None:
        """Kept, under the digest it has rather than the one it was filed under.

        An archive carries a snapshot under the digest of the file inside it,
        and a library read out of zotero.org keeps files whose digest is not
        the one the item claims -- a WebDAV library is full of them. Refusing
        an entry that disagrees with its name would refuse exactly the files a
        migration is trying to rescue; storing it under that name would let an
        archive replace another library's file.
        """
        archive = await self.make_archive(session, tmp_path)
        digest = storage.file_digest(SNAPSHOT)
        tampered = tmp_path / "tampered.zip"
        with (
            zipfile.ZipFile(archive) as source,
            zipfile.ZipFile(tampered, "w") as rewritten,
        ):
            for entry in source.namelist():
                body = source.read(entry)
                rewritten.writestr(entry, b"something else" if entry.endswith(digest) else body)

        target_session, target_storage = target
        await make_user(target_session, user_id=1, username="octocat")
        await transfer.import_library(target_session, archive=tampered, storage_root=target_storage)

        own = storage.file_digest(b"something else")
        assert storage.file_path(target_storage, own).read_bytes() == b"something else"
        assert not storage.file_path(target_storage, digest).exists()
        attachment = await target_session.scalar(select(Item).where(Item.key == "BG92XXQJ"))
        assert attachment is not None
        assert attachment.registered_md5 == own
        assert attachment.field_values()["md5"] == digest


class TestRefusals:
    async def test_exporting_a_library_that_is_not_there_is_rejected(
        self, session: AsyncSession, tmp_path: Path
    ) -> None:
        with pytest.raises(NotFoundError):
            await transfer.export_library(
                session,
                library_type=LibraryType.USER,
                owner_id=99,
                storage_root=tmp_path,
                destination=tmp_path / "x.zip",
            )

    async def test_restoring_over_a_library_with_objects_is_refused(
        self, session: AsyncSession, tmp_path: Path
    ) -> None:
        # Merging two libraries is not what a restore does, and doing it by
        # accident would be unrecoverable.
        await make_user(session, user_id=1, username="octocat")
        library = await get_library(session, LibraryType.USER, 1)
        await populate(session, library, tmp_path / "storage")

        archive = await transfer.export_library(
            session,
            library_type=LibraryType.USER,
            owner_id=1,
            storage_root=tmp_path / "storage",
            destination=tmp_path / "library.zip",
        )

        with pytest.raises(InvalidInputError, match="not empty"):
            await transfer.import_library(
                session, archive=archive, storage_root=tmp_path / "storage"
            )

    async def test_replacing_is_allowed_when_asked_for(
        self, session: AsyncSession, tmp_path: Path
    ) -> None:
        await make_user(session, user_id=1, username="octocat")
        library = await get_library(session, LibraryType.USER, 1)
        await populate(session, library, tmp_path / "storage")
        before = await snapshot(session, library)

        archive = await transfer.export_library(
            session,
            library_type=LibraryType.USER,
            owner_id=1,
            storage_root=tmp_path / "storage",
            destination=tmp_path / "library.zip",
        )
        restored = await transfer.import_library(
            session, archive=archive, storage_root=tmp_path / "storage", replace=True
        )

        assert await snapshot(session, restored) == before

    async def test_restoring_into_a_missing_library_is_rejected(
        self, tmp_path: Path, session: AsyncSession, target: tuple[AsyncSession, Path]
    ) -> None:
        # Accounts are not in the export -- it carries a library, not the user
        # who owns it -- so the owner has to exist first.
        await make_user(session, user_id=1, username="octocat")
        library = await get_library(session, LibraryType.USER, 1)
        await populate(session, library, tmp_path / "storage")
        archive = await transfer.export_library(
            session,
            library_type=LibraryType.USER,
            owner_id=1,
            storage_root=tmp_path / "storage",
            destination=tmp_path / "library.zip",
        )

        target_session, target_storage = target

        with pytest.raises(NotFoundError):
            await transfer.import_library(
                target_session, archive=archive, storage_root=target_storage
            )


class TestArchive:
    async def test_the_manifest_says_what_produced_it(
        self, session: AsyncSession, tmp_path: Path
    ) -> None:
        # A backup nobody can identify later is a backup nobody trusts.
        import json
        import zipfile

        await make_user(session, user_id=1, username="octocat")
        library = await get_library(session, LibraryType.USER, 1)
        await populate(session, library, tmp_path / "storage")

        archive = await transfer.export_library(
            session,
            library_type=LibraryType.USER,
            owner_id=1,
            storage_root=tmp_path / "storage",
            destination=tmp_path / "library.zip",
        )

        with zipfile.ZipFile(archive) as bundle:
            manifest = json.loads(bundle.read("manifest.json"))

        assert manifest["format"] == transfer.FORMAT_VERSION
        assert manifest["library"] == {"type": "user", "id": 1, "version": 37}
        assert manifest["counts"]["items"] == 3
        assert manifest["counts"]["files"] == 1

    async def test_each_collection_and_tag_lists_its_own_items(
        self, session: AsyncSession, tmp_path: Path
    ) -> None:
        """Each collection and tag names exactly the items filed under it."""
        import json

        await make_user(session, user_id=1, username="octocat")
        library = await get_library(session, LibraryType.USER, 1)
        first = await make_item(session, library, key="FIRST234")
        second = await make_item(session, library, key="SECOND23")
        both = await make_item(session, library, key="BOTH2345")
        await make_collection(session, library, key="COLLA234", items=[first, both])
        await make_collection(session, library, key="COLLB234", items=[second, both])
        await make_collection(session, library, key="EMPTY234")
        for item, name in ((first, "red"), (both, "red"), (second, "blue"), (both, "blue")):
            await tag_item(session, library, item, name)

        archive = await transfer.export_library(
            session,
            library_type=LibraryType.USER,
            owner_id=1,
            storage_root=tmp_path / "storage",
            destination=tmp_path / "library.zip",
        )

        with zipfile.ZipFile(archive) as bundle:
            collections = json.loads(bundle.read("collections.json"))
            tags = json.loads(bundle.read("tags.json"))
        assert {c["key"]: c["items"] for c in collections} == {
            "COLLA234": ["BOTH2345", "FIRST234"],
            "COLLB234": ["BOTH2345", "SECOND23"],
            "EMPTY234": [],
        }
        assert {t["name"]: t["items"] for t in tags} == {
            "red": ["BOTH2345", "FIRST234"],
            "blue": ["BOTH2345", "SECOND23"],
        }

    async def test_attachment_files_are_stored_as_they_are(
        self, session: AsyncSession, tmp_path: Path
    ) -> None:
        """A PDF barely compresses, and deflating it is most of an export's time."""
        await make_user(session, user_id=1, username="octocat")
        library = await get_library(session, LibraryType.USER, 1)
        await populate(session, library, tmp_path / "storage")

        archive = await transfer.export_library(
            session,
            library_type=LibraryType.USER,
            owner_id=1,
            storage_root=tmp_path / "storage",
            destination=tmp_path / "library.zip",
        )

        with zipfile.ZipFile(archive) as bundle:
            files = [info for info in bundle.infolist() if info.filename.startswith("files/")]
        assert files
        assert {info.compress_type for info in files} == {zipfile.ZIP_STORED}

    async def test_an_archive_from_the_future_is_refused(
        self, session: AsyncSession, tmp_path: Path
    ) -> None:
        import json
        import zipfile

        archive = tmp_path / "future.zip"
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr("manifest.json", json.dumps({"format": transfer.FORMAT_VERSION + 1}))

        with pytest.raises(InvalidInputError, match="format"):
            await transfer.import_library(session, archive=archive, storage_root=tmp_path)

    async def test_something_that_is_not_a_zip_is_refused_as_such(self, tmp_path: Path) -> None:
        """A readable refusal rather than a traceback: the browser can upload
        whatever a file picker gave it."""
        archive = tmp_path / "holiday.jpg"
        archive.write_bytes(b"\xff\xd8\xff\xe0 not a zip")

        with pytest.raises(InvalidInputError, match="not an altero library archive"):
            transfer.read_manifest(archive)

    async def test_a_file_named_anything_but_a_digest_is_refused(
        self, session: AsyncSession, tmp_path: Path
    ) -> None:
        """A stored file's name is joined onto the file store's root, so an
        archive that names one `../../…` would write outside it. Refused
        before a single row is written, not while the files are unpacked."""
        import json
        import zipfile

        await make_user(session, user_id=1, username="octocat")
        archive = tmp_path / "hostile.zip"
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr(
                "manifest.json",
                json.dumps(
                    {
                        "format": transfer.FORMAT_VERSION,
                        "library": {"type": "user", "id": 1, "version": 1},
                    }
                ),
            )
            bundle.writestr("files/../../../../etc/altero-was-here", b"owned")

        with pytest.raises(InvalidInputError, match="impossible name"):
            await transfer.import_library(
                session, archive=archive, storage_root=tmp_path / "storage"
            )

        assert not (tmp_path / "storage").exists()


class TestRestoringIntoAChosenLibrary:
    """``into`` is what the browser restores through.

    There the target is decided by who is signed in, so the library named in
    the manifest must not be the one that gets written to -- otherwise an
    uploaded file could name somebody else's library and be restored over it.
    """

    async def test_the_contents_land_in_the_library_the_caller_chose(
        self, session: AsyncSession, tmp_path: Path
    ) -> None:
        await make_user(session, user_id=1, username="octocat")
        await make_user(session, user_id=2, username="grace", display_name="Grace")
        source = await get_library(session, LibraryType.USER, 1)
        await populate(session, source, tmp_path / "storage")
        expected = await snapshot(session, source)

        archive = await transfer.export_library(
            session,
            library_type=LibraryType.USER,
            owner_id=1,
            storage_root=tmp_path / "storage",
            destination=tmp_path / "library.zip",
        )
        target = await get_library(session, LibraryType.USER, 2)
        restored = await transfer.import_library(
            session, archive=archive, storage_root=tmp_path / "storage", into=target
        )

        assert restored.id == target.id
        # Everything the archive carried, at the versions it carried them. The
        # name is the one thing that stays the target library's own, and has a
        # test of its own below.
        actual = await snapshot(session, restored)
        assert actual["library"]["version"] == expected["library"]["version"]
        assert {name: rows for name, rows in actual.items() if name != "library"} == {
            name: rows for name, rows in expected.items() if name != "library"
        }

    async def test_the_library_named_in_the_archive_is_left_alone(
        self, session: AsyncSession, tmp_path: Path
    ) -> None:
        await make_user(session, user_id=1, username="octocat")
        await make_user(session, user_id=2, username="grace", display_name="Grace")
        source = await get_library(session, LibraryType.USER, 1)
        await populate(session, source, tmp_path / "storage")
        before = await snapshot(session, source)

        archive = await transfer.export_library(
            session,
            library_type=LibraryType.USER,
            owner_id=1,
            storage_root=tmp_path / "storage",
            destination=tmp_path / "library.zip",
        )
        target = await get_library(session, LibraryType.USER, 2)
        await transfer.import_library(
            session, archive=archive, storage_root=tmp_path / "storage", into=target
        )

        assert await snapshot(session, source) == before

    async def test_the_chosen_library_keeps_its_own_name(
        self, session: AsyncSession, tmp_path: Path
    ) -> None:
        """A name belongs to the library, not to what is in it -- and a group's
        also lives on its `Group` row, which no archive carries."""
        await make_user(session, user_id=1, username="octocat")
        await make_user(session, user_id=2, username="grace", display_name="Grace")
        source = await get_library(session, LibraryType.USER, 1)
        source.name = "Mona Lisa"
        await populate(session, source, tmp_path / "storage")

        archive = await transfer.export_library(
            session,
            library_type=LibraryType.USER,
            owner_id=1,
            storage_root=tmp_path / "storage",
            destination=tmp_path / "library.zip",
        )
        target = await get_library(session, LibraryType.USER, 2)
        restored = await transfer.import_library(
            session, archive=archive, storage_root=tmp_path / "storage", into=target
        )

        assert restored.name == "Grace"
