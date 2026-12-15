"""What a library costs on disk.

The number zotero.org cannot report and a self-hosted instance can. Files are
stored once per digest, so a file attached in two libraries is on disk once and
in both libraries' accounts: what each library would cost on its own is not
what the instance is paying, and an operator asked to plan for disk needs both.
"""

import os
from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from altero.models import Library, LibraryType
from altero.services import storage, storagestats
from altero.services.auth import get_library
from tests.factories import make_group, make_item, make_user


@pytest.fixture
def store(tmp_path: Path) -> Path:
    """A file store of this test's own, where the settings fixture puts one."""
    return tmp_path / "storage"


def put_file(root: Path, digest: str, body: bytes) -> None:
    """Write bytes into the store the way an upload would."""
    path = storage.file_path(root, digest)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)


async def personal_library(session: AsyncSession) -> Library:
    """Return the library `make_user` gives an account."""
    await make_user(session)
    return await get_library(session, LibraryType.USER, 1)


def age(root: Path, digest: str, *, hours: int) -> None:
    """Backdate a stored file, as if it had been sitting there."""
    path = storage.file_path(root, digest)
    when = path.stat().st_mtime - hours * 3600
    os.utime(path, (when, when))


DIGEST = "0" * 32
OTHER = "1" * 32


class TestWhatALibraryHolds:
    async def test_it_counts_items_collections_and_tags(
        self, session: AsyncSession, store: Path
    ) -> None:
        library = await personal_library(session)
        await make_item(session, library)
        await make_item(session, library, deleted=True)

        report = await storagestats.collect(session, store)

        (entry,) = report.libraries
        assert entry.items == 2
        assert entry.trashed == 1

    async def test_it_reports_the_library_version(self, session: AsyncSession, store: Path) -> None:
        """The other half of what motivation.md asks an operator view for."""
        library = await personal_library(session)
        library.version = 17
        await session.commit()

        report = await storagestats.collect(session, store)

        assert report.libraries[0].version == 17


class TestNominalAgainstReal:
    async def test_a_shared_file_is_counted_once_on_disk_and_twice_in_libraries(
        self, session: AsyncSession, store: Path
    ) -> None:
        personal = await personal_library(session)
        group = await make_group(session, group_id=100, owner_id=1)
        put_file(store, DIGEST, b"x" * 1000)
        for library in (personal, group):
            await make_item(session, library, item_type="attachment", fields={"md5": DIGEST})

        report = await storagestats.collect(session, store)

        assert report.nominal_bytes == 2000
        assert report.real_bytes == 1000
        assert report.saved_bytes == 1000

    async def test_one_library_pays_the_whole_of_its_own_file(
        self, session: AsyncSession, store: Path
    ) -> None:
        library = await personal_library(session)
        put_file(store, DIGEST, b"x" * 1000)
        await make_item(session, library, item_type="attachment", fields={"md5": DIGEST})

        report = await storagestats.collect(session, store)

        assert report.libraries[0].bytes == 1000

    async def test_the_same_file_attached_twice_in_one_library_is_counted_once(
        self, session: AsyncSession, store: Path
    ) -> None:
        """A library is charged for bytes, not for attachments."""
        library = await personal_library(session)
        put_file(store, DIGEST, b"x" * 1000)
        for _ in range(2):
            await make_item(session, library, item_type="attachment", fields={"md5": DIGEST})

        report = await storagestats.collect(session, store)

        assert report.libraries[0].bytes == 1000
        assert report.libraries[0].files == 1


class TestWhatDoesNotAddUp:
    async def test_a_file_nothing_references_is_an_orphan(
        self, session: AsyncSession, store: Path
    ) -> None:
        await personal_library(session)
        put_file(store, OTHER, b"y" * 500)

        report = await storagestats.collect(session, store)

        assert report.orphan_files == 1
        assert report.orphan_bytes == 500

    async def test_an_attachment_with_no_bytes_is_reported_as_missing(
        self, session: AsyncSession, store: Path
    ) -> None:
        """A restore that lost its files looks exactly like this."""
        library = await personal_library(session)
        await make_item(session, library, item_type="attachment", fields={"md5": DIGEST})

        report = await storagestats.collect(session, store)

        assert report.missing_files == 1
        assert report.libraries[0].missing == 1

    async def test_a_store_that_was_never_written_to_is_not_an_error(
        self, session: AsyncSession, store: Path
    ) -> None:
        """An instance where nobody has uploaded anything has no directory."""
        await personal_library(session)

        report = await storagestats.collect(session, store / "never-used")

        assert report.real_bytes == 0
        assert report.orphan_files == 0


class TestTheLibrariesItNames:
    async def test_a_library_is_named_by_type_and_owner(
        self, session: AsyncSession, store: Path
    ) -> None:
        """The pair that addresses it in the API, so an operator can act on it."""
        library = await personal_library(session)
        library.name = "Ada's library"
        await session.commit()

        report = await storagestats.collect(session, store)

        assert report.libraries[0].type is LibraryType.USER
        assert report.libraries[0].owner_id == 1
        assert report.libraries[0].name == "Ada's library"


class TestPurgingOrphans:
    """Deleting bytes is the riskiest thing in the operator layer.

    Never on a timer, and never without a grace period: a file reaches the disk
    before the item row that refers to it is committed, so an upload in flight
    looks exactly like an orphan for as long as that request takes.
    """

    async def test_an_old_orphan_goes_when_it_is_asked_for(
        self, session: AsyncSession, store: Path
    ) -> None:
        await personal_library(session)
        put_file(store, OTHER, b"y" * 500)
        age(store, OTHER, hours=48)

        files, freed = await storagestats.purge_orphans(session, store, grace=timedelta(hours=24))

        assert (files, freed) == (1, 500)
        assert not storage.file_path(store, OTHER).exists()

    async def test_a_file_that_has_just_arrived_is_left_alone(
        self, session: AsyncSession, store: Path
    ) -> None:
        """This is the upload in flight, and it is the whole reason for a grace."""
        await personal_library(session)
        put_file(store, OTHER, b"y" * 500)

        files, freed = await storagestats.purge_orphans(session, store, grace=timedelta(hours=24))

        assert (files, freed) == (0, 0)
        assert storage.file_path(store, OTHER).exists()

    async def test_a_referenced_file_is_never_touched(
        self, session: AsyncSession, store: Path
    ) -> None:
        library = await personal_library(session)
        put_file(store, DIGEST, b"x" * 1000)
        age(store, DIGEST, hours=4000)
        await make_item(session, library, item_type="attachment", fields={"md5": DIGEST})

        files, _ = await storagestats.purge_orphans(session, store, grace=timedelta(hours=24))

        assert files == 0
        assert storage.file_path(store, DIGEST).exists()

    async def test_a_file_in_another_library_is_not_an_orphan(
        self, session: AsyncSession, store: Path
    ) -> None:
        """The digest is shared; only the union of every library counts."""
        personal = await personal_library(session)
        group = await make_group(session, group_id=100, owner_id=1)
        put_file(store, DIGEST, b"x" * 1000)
        age(store, DIGEST, hours=4000)
        await make_item(session, group, item_type="attachment", fields={"md5": DIGEST})
        assert personal is not None

        files, _ = await storagestats.purge_orphans(session, store, grace=timedelta(hours=24))

        assert files == 0


async def reuse(root: Path, body: bytes, how: str) -> None:
    """Hand bytes the store already holds to a new attachment, as a client would."""
    if how == "exists":
        # `authorize`, answering `{"exists": 1}` to an upload declaring them.
        declared = {"md5": storage.file_digest(body), "filesize": len(body)}
        assert storage._already_held(root, declared)
    else:
        # A browser upload of the same bytes, which keeps the copy already held.

        async def chunks() -> AsyncIterator[bytes]:
            yield body

        await storage.receive_bytes(root, chunks(), limit=len(body))


class TestReusedBytes:
    """Bytes already held are attached to a new item without being written again.

    The reference is committed only once the request ends, so until then the
    file still looks like an old orphan: reusing it makes it young again, and
    the purge looks at its age once more before deleting it.
    """

    BODY = b"z" * 300

    @pytest.mark.parametrize("how", ["exists", "upload"])
    async def test_reused_bytes_are_not_an_old_orphan(
        self, session: AsyncSession, store: Path, how: str
    ) -> None:
        await personal_library(session)
        digest = storage.file_digest(self.BODY)
        put_file(store, digest, self.BODY)
        age(store, digest, hours=48)

        await reuse(store, self.BODY, how)
        files, _ = await storagestats.purge_orphans(session, store, grace=timedelta(hours=24))

        assert files == 0
        assert storage.file_path(store, digest).exists()

    @pytest.mark.parametrize("how", ["exists", "upload"])
    async def test_bytes_reused_while_the_purge_runs_are_spared(
        self,
        session: AsyncSession,
        store: Path,
        monkeypatch: pytest.MonkeyPatch,
        how: str,
    ) -> None:
        """Reused after the purge listed its candidates, and referenced only
        after it read the references."""
        await personal_library(session)
        digest = storage.file_digest(self.BODY)
        put_file(store, digest, self.BODY)
        age(store, digest, hours=48)
        references = storagestats._digests_by_library

        async def reused_meanwhile(session: AsyncSession) -> dict[int, set[str]]:
            await reuse(store, self.BODY, how)
            return await references(session)

        monkeypatch.setattr(storagestats, "_digests_by_library", reused_meanwhile)

        files, _ = await storagestats.purge_orphans(session, store, grace=timedelta(hours=24))

        assert files == 0
        assert storage.file_path(store, digest).read_bytes() == self.BODY


def stage(root: Path, digest: str, body: bytes) -> Path:
    """Leave a half-written file where `store_file` would have put one."""
    directory = storage.file_path(root, digest).parent
    directory.mkdir(parents=True, exist_ok=True)
    staged = directory / f"{storage.STAGING_PREFIX}whatever"
    staged.write_bytes(body)
    return staged


class TestFilesLeftHalfWritten:
    """A write into the store that never finished.

    `store_file` writes under a name of its own and moves the file onto its
    digest, so one of these is a process that died between the two. Nothing
    else in here would ever see it: `scan_store` passes over anything not
    named like a digest, which is what keeps an operator's own files out of a
    list of things to delete.
    """

    def test_one_is_not_a_stored_file(self, store: Path) -> None:
        put_file(store, DIGEST, b"x" * 100)
        stage(store, DIGEST, b"half of something")

        assert storagestats.scan_store(store) == {DIGEST: 100}

    async def test_an_abandoned_one_is_swept(self, session: AsyncSession, store: Path) -> None:
        await personal_library(session)
        staged = stage(store, DIGEST, b"y" * 500)
        os.utime(staged, (0, 0))

        files, freed = await storagestats.purge_orphans(session, store, grace=timedelta(hours=24))

        assert (files, freed) == (1, 500)
        assert not staged.exists()

    async def test_one_still_being_written_is_left_alone(
        self, session: AsyncSession, store: Path
    ) -> None:
        """The same grace an upload in flight gets, and for the same reason."""
        await personal_library(session)
        staged = stage(store, DIGEST, b"y" * 500)

        files, freed = await storagestats.purge_orphans(session, store, grace=timedelta(hours=24))

        assert (files, freed) == (0, 0)
        assert staged.exists()


class TestTheWalk:
    """Reading the store is a walk of every file, so it happens off the event loop."""

    @pytest.mark.parametrize("operation", ["collect", "purge"])
    async def test_the_store_is_read_in_a_thread(
        self,
        session: AsyncSession,
        store: Path,
        monkeypatch: pytest.MonkeyPatch,
        operation: str,
    ) -> None:
        import threading

        put_file(store, "a" * 32, b"orphan")
        age(store, "a" * 32, hours=48)
        scanned_on: list[str] = []
        scandir = os.scandir

        def recording(path: Any) -> Any:
            scanned_on.append(threading.current_thread().name)
            return scandir(path)

        monkeypatch.setattr(os, "scandir", recording)
        if operation == "collect":
            usage = await storagestats.collect(session, store)
            assert usage.orphan_files == 1
        else:
            files, _ = await storagestats.purge_orphans(session, store, grace=timedelta(hours=24))
            assert files == 1

        assert scanned_on
        assert threading.main_thread().name not in scanned_on
