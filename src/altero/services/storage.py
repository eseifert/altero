"""The attachment file protocol.

Uploading a file takes three requests: the client asks permission and declares
what it is about to send, sends the bytes, then tells the server they arrived.
The upstream server hands out an S3 URL for the middle step; altero has no S3, so
it takes the bytes itself and the authorization step points back at this server.

Files are stored under the MD5 of their own bytes rather than their name, so
the same file attached twice is stored once, and a client that already knows
the digest can be told the upload is unnecessary. A snapshot ZIP is stored
under the ZIP's digest, as upstream keys it: its ``md5`` describes the file
inside, which other bytes -- another client's ZIP of the same page, or a file
that is not that page at all -- can claim too. Named by anything but their own
content, the bytes behind a digest could be replaced by whoever claimed it.
"""

import asyncio
import hashlib
import logging
import mimetypes
import os
import re
import shutil
import tempfile
import time
import unicodedata
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import IO, Any, BinaryIO

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from altero.errors import (
    InvalidInputError,
    NotFoundError,
    PreconditionFailedError,
    PreconditionRequiredError,
    RequestTooLargeError,
)
from altero.keys import generate_api_key
from altero.models import Item, ItemField, Library, StorageDownload, StorageUpload
from altero.services.auth import Access, Credential, get_access
from altero.services.items import confined_to_collections, note_content
from altero.services.itemwrites import check_file_name

logger = logging.getLogger("altero.storage")

#: Fields an attachment carries once a file is attached to it.
FILE_FIELDS = ("filename", "md5", "mtime", "contentType", "charset")

#: How long the permission a download redirect hands out is good for.
#:
#: Long enough that a client which queues its downloads does not lose the
#: one it was given, short enough that finding it later in an access log is
#: worth nothing. The transfer itself may take far longer: the permission is
#: checked when the request arrives and not again, so a slow file is not cut
#: off half way.
DOWNLOAD_LIFETIME = timedelta(minutes=5)


#: A stored file is named by its digest and nothing else.
_FILE_DIGEST = re.compile(r"[0-9a-f]{32}")


def file_digest(body: bytes) -> str:
    """Return the digest a file is stored under."""
    return hashlib.md5(body, usedforsecurity=False).hexdigest()


def is_file_digest(md5: str) -> bool:
    """Whether ``md5`` is a 32-character hexadecimal digest and nothing more."""
    return bool(_FILE_DIGEST.fullmatch(md5))


def file_path(root: Path, md5: str) -> Path:
    """Return where the bytes with this digest live.

    Fanned out by the first two characters so one directory does not end up
    holding every file in the library.

    The digest names the file to serve and is joined onto ``root`` to find it,
    so a value that is not a digest -- an absolute or dotted string left in a
    row written before ``md5`` was validated on the way in -- would resolve a
    path outside the store. It is refused here, the one place every read, write
    and sweep turns a digest into a path, so nothing downstream can escape.
    """
    if not is_file_digest(md5):
        raise NotFoundError("Not found")
    return root / md5[:2] / md5


#: What a file being written into the store is called until it is whole.
#:
#: Not a digest, so `storagestats.scan_store` passes it over the way it passes
#: over anything else an operator left in the directory; one abandoned by a
#: process that died mid-write is removed by `storagestats.purge_orphans`.
STAGING_PREFIX = ".altero-"


def _sync_directory(directory: Path) -> None:
    """Force a directory entry to the device, where the platform allows it.

    Without this the file can be whole and still nameless after a power loss,
    while the row saying its bytes arrived was committed straight afterwards.
    Best effort, because the failure it prevents is a *missing* file -- which
    `check_preconditions` already treats as an upload waiting to happen -- and
    refusing an upload because a mount will not sync a directory would trade a
    repairable state for a broken one.
    """
    try:
        descriptor = os.open(directory, os.O_RDONLY)
    except OSError:  # pragma: no cover - a mount that will not open a directory
        logger.debug("Could not open %s to sync it", directory)
        return
    try:
        os.fsync(descriptor)
    except OSError:  # pragma: no cover - a mount that will not sync a directory
        logger.debug("Could not sync %s", directory)
    finally:
        os.close(descriptor)


def store_file(root: Path, md5: str, body: bytes) -> None:
    """Put ``body`` in the store under ``md5``, whole or not at all.

    The store is addressed by digest, so a file's name is a promise about its
    contents and nothing asks more than `Path.is_file` before believing it:
    `authorize` answers ``{"exists": 1}`` and attaches the metadata without
    receiving a byte, `check_preconditions` treats the attachment as backed,
    and the desktop client counts an attachment it registered as synced for
    good. Writing straight to the digest path therefore turns one bad
    moment -- a crash, a full disk, a device error, a remote mount dropping
    out -- into permanent corruption that `storagestats` cannot even see,
    since it counts digests with *no* file.

    So the bytes go to a name of their own in the destination directory and
    are moved onto the digest path by `os.replace`, one step on POSIX: the
    digest path holds the whole file or does not exist. A name of their own
    because two clients zipping one snapshot produce different archives under
    the same digest, and a shared staging name would let them write over each
    other. In the destination directory because the move must not cross a
    device.

    The sync before the move is what turns a lost write into an error rather
    than a shorter file: a network or FUSE mount commonly reports ENOSPC and
    device errors at close or sync and not at write. There is deliberately no
    fallback to copying where `os.replace` is refused or not atomic, which
    happens on object-store mounts: a copy over the destination is exactly the
    torn write this avoids, and a failed upload the client repeats is the
    right outcome. The mode is set explicitly because `mkstemp` creates 0600
    and the store has always held 0644, which anything reading it from outside
    the server depends on.
    """
    path = file_path(root, md5)
    handle, staged = _staging_file(path)
    try:
        handle.write(body)
        _put_in_place(handle, staged, path)
    except BaseException:
        # Not `Exception`: a client that goes away mid-write cancels the task,
        # which is the very case this is here for.
        _abandon(handle, staged)
        raise


def store_stream(root: Path, md5: str, source: IO[bytes]) -> None:
    """:func:`store_file` for bytes read from ``source`` rather than held in memory."""
    path = file_path(root, md5)
    handle, staged = _staging_file(path)
    try:
        shutil.copyfileobj(source, handle, WRITE_BUFFER_BYTES)
        _put_in_place(handle, staged, path)
    except BaseException:
        _abandon(handle, staged)
        raise


def _staging_file(path: Path) -> tuple[BinaryIO, Path]:
    """Open a file of its own beside ``path`` for bytes on their way there."""
    return _staging_in(path.parent)


def _staging_in(directory: Path) -> tuple[BinaryIO, Path]:
    """Open a file of its own in ``directory`` for bytes on their way into the store."""
    directory.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(dir=directory, prefix=STAGING_PREFIX)
    handle = os.fdopen(descriptor, "wb")
    os.fchmod(handle.fileno(), 0o644)
    return handle, Path(name)


def _put_in_place(handle: BinaryIO, staged: Path, path: Path) -> None:
    """Sync the staged bytes and move them onto ``path`` in one step."""
    with handle:
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(staged, path)
    _sync_directory(path.parent)


def _abandon(handle: BinaryIO, staged: Path) -> None:
    handle.close()
    staged.unlink(missing_ok=True)


#: How much of an upload is gathered before it goes to a thread to be hashed and
#: written. A trip per 64 KB network chunk cost a third of the throughput; at
#: this size it is within a tenth of reading the body whole.
WRITE_BUFFER_BYTES = 4 * 1024 * 1024


def _absorb(handle: BinaryIO, digest: Any, chunk: bytes) -> None:
    digest.update(chunk)
    handle.write(chunk)


async def receive_file(
    root: Path, upload: StorageUpload, chunks: AsyncIterator[bytes], *, limit: int
) -> None:
    """Write an upload's bytes into the store as they arrive, checking they are what was promised.

    A wrong size or digest means the transfer went wrong or the client described
    a different file, and the store holds the file whole or not at all, as
    :func:`store_file` explains. The bytes go to a staging file a
    chunk at a time, hashed on the way, and the writing, hashing and syncing
    happen in threads -- so neither memory nor the event loop has to hold a
    file of up to a gigabyte.

    Raises:
        RequestTooLargeError: As soon as more than ``limit`` bytes arrive.
        InvalidInputError: If the size or the digest is not the one promised.
    """
    path = file_path(root, stored_digest(upload))
    handle, staged = await asyncio.to_thread(_staging_file, path)
    digest = hashlib.md5(usedforsecurity=False)
    size = 0
    pending: list[bytes] = []
    pending_size = 0
    try:
        async for chunk in chunks:
            size += len(chunk)
            if size > limit:
                raise RequestTooLargeError("File is too large")
            if size > upload.filesize:
                # Past the promised size the rest is only counted, so the
                # refusal can say how much arrived.
                continue
            pending.append(chunk)
            pending_size += len(chunk)
            if pending_size >= WRITE_BUFFER_BYTES:
                await asyncio.to_thread(_absorb, handle, digest, b"".join(pending))
                pending, pending_size = [], 0
        if pending:
            await asyncio.to_thread(_absorb, handle, digest, b"".join(pending))
        if size != upload.filesize:
            raise InvalidInputError(
                f"Uploaded file has wrong size (expected {upload.filesize}, got {size})"
            )
        # For a zipped upload the bytes are the archive, so they are checked
        # against its digest; `md5` still identifies the original file.
        expected = stored_digest(upload)
        if digest.hexdigest() != expected:
            raise InvalidInputError(f"Uploaded file has wrong md5 (expected {expected})")
        await asyncio.to_thread(_put_in_place, handle, staged, path)
    except BaseException:
        # A close and an unlink, done here rather than awaited: a cancelled
        # task should not have to wait for a thread to clean up after it.
        _abandon(handle, staged)
        raise


def stored_digest(upload: StorageUpload) -> str:
    """The name an upload's bytes go under: their own digest, the archive's for a snapshot."""
    return upload.zip_md5 or upload.md5


async def store_by_content(
    root: Path, source: IO[bytes], *, stored: dict[str, int] | None = None
) -> str:
    """:func:`receive_bytes` for a file read from ``source``. Returns its digest.

    For bytes whose name came from somebody else -- an archive's ``files/``
    entry names what it says is inside -- so the name the store gives them is
    the one their content earns, and no archive can put bytes under a digest
    another library's attachment uses.
    """

    async def chunks() -> AsyncIterator[bytes]:
        while chunk := await asyncio.to_thread(source.read, WRITE_BUFFER_BYTES):
            yield chunk

    md5, _ = await receive_bytes(root, chunks(), limit=1 << 62, stored=stored)
    return md5


async def receive_bytes(
    root: Path,
    chunks: AsyncIterator[bytes],
    *,
    limit: int,
    stored: dict[str, int] | None = None,
) -> tuple[str, int]:
    """Write bytes nobody described in advance into the store. Returns their digest and size.

    :func:`receive_file` for an upload with no authorization step before it,
    which is the browser's: the file is the request, so its digest is learnt
    by reading it rather than checked against a promise. That decides where it
    is staged -- in the store's root, since the directory it belongs in is not
    known until the last byte -- and nothing else: the same staging name, the
    same sync and the same one-step move, so the store still holds a file
    whole or not at all.

    Bytes already held under that digest are kept and the new copy dropped, as
    :func:`authorize` answers ``{"exists": 1}`` for them. The two are the same
    file -- or the held one is an archive of it, a snapshot, which is what the
    desktop asked to keep.

    Args:
        stored: Where to record bytes new to the store, by digest, with the
            time they were written in nanoseconds, for :func:`discard_stored`.

    Raises:
        RequestTooLargeError: As soon as more than ``limit`` bytes arrive.
    """
    handle, staged = await asyncio.to_thread(_staging_in, root)
    digest = hashlib.md5(usedforsecurity=False)
    size = 0
    pending: list[bytes] = []
    pending_size = 0
    try:
        async for chunk in chunks:
            size += len(chunk)
            if size > limit:
                raise RequestTooLargeError("File is too large")
            pending.append(chunk)
            pending_size += len(chunk)
            if pending_size >= WRITE_BUFFER_BYTES:
                await asyncio.to_thread(_absorb, handle, digest, b"".join(pending))
                pending, pending_size = [], 0
        if pending:
            await asyncio.to_thread(_absorb, handle, digest, b"".join(pending))
        md5 = digest.hexdigest()
        path = file_path(root, md5)
        if await asyncio.to_thread(_reuse, path):
            _abandon(handle, staged)
            if stored is not None and md5 in stored:
                # Its own bytes again, which are no reuse by anybody else.
                stored[md5] = path.stat().st_mtime_ns
        else:
            await asyncio.to_thread(path.parent.mkdir, parents=True, exist_ok=True)
            await asyncio.to_thread(_put_in_place, handle, staged, path)
            if stored is not None:
                stored[md5] = path.stat().st_mtime_ns
    except BaseException:
        _abandon(handle, staged)
        raise
    return md5, size


def discard_stored(root: Path, stored: dict[str, int]) -> None:
    """Remove the files :func:`receive_bytes` recorded in ``stored``, unless reused since.

    For a request that stored them and then failed, so that nothing it wrote
    references them. Another request may have reused one meanwhile, which
    touches it: each is moved aside before its time is compared, and put back
    if it changed, so a request reusing it either kept it or finds it gone and
    sends its bytes again.
    """
    for digest, written in stored.items():
        path = file_path(root, digest)
        aside = path.with_name(f"{STAGING_PREFIX}{digest}")
        try:
            os.rename(path, aside)
            if aside.stat().st_mtime_ns == written:
                aside.unlink()
            else:
                os.replace(aside, path)
        except OSError:
            logger.warning("Could not remove %s", path)


#: Characters the desktop takes out of a file name, and what it does with the rest.
_UNSAFE_IN_NAME = re.compile(r'[/\\?*:|"<>]')
_BLANKS_IN_NAME = re.compile(r"[\r\n\t]+")
_THIN_SPACES = re.compile(r"[\u2000-\u200A]")
_ZERO_WIDTH = re.compile(r"[\u200B-\u200E]")
_LINE_SEPARATORS = re.compile(r"[\u2028-\u2029]")
_NOT_XML = re.compile(r"[\u0000-\u0008\u000b\u000c\u000e-\u001f\ud800-\udfff\ufffe\uffff]")
_BIDI_ISOLATES = re.compile(r"[\u2068\u2069]")


def valid_file_name(name: str) -> str:
    """Return ``name`` as the desktop would store it, ``Zotero.File.getValidFileName``.

    In the same order, so a file put here is called what the desktop would
    have called it. That includes its quirks: one leading dot goes and a
    second stays, and a name with nothing left is ``_``.
    """
    name = _UNSAFE_IN_NAME.sub("", name)
    name = _BLANKS_IN_NAME.sub(" ", name)
    name = _THIN_SPACES.sub(" ", name)
    name = _ZERO_WIDTH.sub("", name)
    name = _LINE_SEPARATORS.sub(" ", name)
    name = _NOT_XML.sub("", name)
    name = unicodedata.normalize("NFC", name)
    name = _BIDI_ISOLATES.sub("", name)
    name = name.removeprefix(".")
    if name in ("", ".", ".."):
        return "_"
    return name


def describe_file(content_type: str | None, filename: str) -> tuple[str, str]:
    """Return the content type and charset to record for a file sent as ``content_type``.

    What the sender said, when it said something: a browser names a file's
    type from the operating system's table. ``application/octet-stream`` and
    nothing at all are a sender that does not know, and the name is asked
    instead -- the desktop sniffs the bytes, which is more than a name can
    tell, so a file whose type neither knows is recorded as unknown.
    """
    media, _, parameters = (content_type or "").partition(";")
    media = media.strip().lower()
    charset = ""
    for parameter in parameters.split(";"):
        name, _, value = parameter.partition("=")
        if name.strip().lower() == "charset":
            charset = value.strip().strip('"').lower()
    if not media or media == "application/octet-stream":
        media = mimetypes.guess_type(filename, strict=False)[0] or "application/octet-stream"
    return media, charset


def _discard(path: Path) -> None:
    """Take a file out of the store, leaving the state a client can repair.

    A stored file whose contents are not the digest it is named for backs
    nothing correctly, for any item claiming that digest. Removing it is what
    lets the damage be seen and mended: `stored_md5` answers ``None``,
    `check_preconditions` lets whoever holds the bytes send them again,
    `stored_file` answers 404 and the Storage screen counts it as missing.
    """
    try:
        path.unlink(missing_ok=True)
    except OSError:  # pragma: no cover - a file somebody else removed
        logger.warning("Could not remove %s", path)


async def _require_attachment(session: AsyncSession, item: Item) -> None:
    if item.item_type != "attachment":
        raise InvalidInputError("File uploads are only valid for attachments")
    mode = await session.scalar(
        select(ItemField.value).where(ItemField.item_id == item.id, ItemField.field == "linkMode")
    )
    if mode in ("linked_file", "linked_url"):
        # A link names a file elsewhere: bytes uploaded for one were stored,
        # registered, and served to clients that never asked for them.
        raise InvalidInputError("Cannot upload file for linked file/URL attachment item")


def current_md5(item: Item) -> str | None:
    """Return the digest the item claims, if it claims one."""
    return item.field_values().get("md5") or None


def stored_md5(item: Item, root: Path) -> str | None:
    """Return the digest of the file the item actually has, if it has one.

    The digest an upload registered (:attr:`Item.registered_md5`), not the one
    the item claims: a claim is metadata a client may write, and the bytes are
    what was sent.

    An attachment can name a digest this server has never held. A library
    migrated out of zotero.org whose files were kept on WebDAV is the ordinary
    way in -- zotero.org serves the digest and mtime the WebDAV server recorded
    and has none of the bytes -- and a sweep of unreferenced files or a restore
    without them reaches the same place from the other end. `stored_file`
    already answers 404 for those, and this is the same question asked before a
    write.
    """
    md5 = item.registered_md5
    # A non-digest here is a poisoned row; `is_file_digest` keeps this answering
    # ``None`` for it rather than letting `file_path` refuse, as the docstring
    # promises. The read routes still answer 404 through `stored_file`.
    return md5 if md5 and is_file_digest(md5) and file_path(root, md5).is_file() else None


def check_preconditions(
    item: Item, if_match: str | None, if_none_match: str | None, root: Path
) -> None:
    """Fail unless the file the client believes is attached is the one that is.

    ``If-None-Match: *`` means "only if there is no file yet"; ``If-Match``
    names the digest being replaced. One or the other is required, so a client
    working from stale information cannot overwrite a newer file.

    They ask different questions of the same attachment, and both answers point
    the same way when the bytes are missing. Whether there *is* a file is asked
    of the store, so an item claiming a digest nothing backs is open to the
    client holding the file. Which file is being replaced is asked of the item,
    because a client's stored hash was taken from the item and matching it is
    the proof that the client is not working from something stale.
    """
    if if_none_match is not None:
        if if_none_match != "*":
            raise InvalidInputError("Only If-None-Match: * is supported")
        if stored_md5(item, root) is not None:
            raise PreconditionFailedError("If-None-Match: * set but file exists")
        return

    if if_match is not None:
        if current_md5(item) != if_match:
            raise PreconditionFailedError("If-Match set but file does not match")
        return

    raise PreconditionRequiredError("If-Match or If-None-Match must be provided")


#: The longest each declared value may be: the widths of the columns
#: :class:`~altero.models.StorageUpload` keeps them in until the bytes arrive.
_DECLARED_LENGTHS = {"filename": 255, "contentType": 255, "charset": 64}


def parse_authorization(form: dict[str, str]) -> dict[str, Any]:
    """Read and check what the client says it is about to upload."""
    missing = [name for name in ("md5", "filename", "filesize", "mtime") if not form.get(name)]
    if missing:
        raise InvalidInputError(f"{missing[0]} not provided")

    md5 = form["md5"]
    if len(md5) != 32 or not all(c in "0123456789abcdef" for c in md5.lower()):
        raise InvalidInputError(f"Invalid md5 '{md5}'")

    try:
        filesize = int(form["filesize"])
        mtime = int(form["mtime"])
    except ValueError:
        raise InvalidInputError("Invalid filesize or mtime") from None
    if filesize < 0:
        raise InvalidInputError("Invalid filesize")
    # Both columns are 64 bits; past that the database refused the statement.
    if filesize >= 2**63 or not -(2**63) <= mtime < 2**63:
        raise InvalidInputError("Invalid filesize or mtime")

    # A snapshot is uploaded as a ZIP. `md5` then describes the original file
    # while the bytes on the wire are the archive, so the transfer has to be
    # checked against `zipMD5`; `filesize` already refers to the archive.
    zip_md5 = (form.get("zipMD5") or "").lower() or None
    if zip_md5 and not is_file_digest(zip_md5):
        # Hexadecimal, as `md5` above and as upstream checks it. Thirty-two
        # characters of anything were authorized, and the archive could then
        # never be stored or served under the name it was registered by.
        raise InvalidInputError(f"Invalid zipMD5 '{zip_md5}'")

    # Wider than the columns an upload waits in, PostgreSQL failed the request
    # with a 500 that the client would only retry. Upstream fails too.
    for name, limit in _DECLARED_LENGTHS.items():
        if len(form.get(name) or "") > limit:
            raise InvalidInputError(f"{name} cannot be longer than {limit} characters")

    return {
        "md5": md5.lower(),
        "filename": form["filename"],
        "filesize": filesize,
        "mtime": mtime,
        "content_type": form.get("contentType", ""),
        "charset": form.get("charset", ""),
        "zip_md5": zip_md5,
        "zip_filename": form.get("zipFilename", ""),
    }


async def authorize(
    session: AsyncSession,
    library: Library,
    item: Item,
    declared: dict[str, Any],
    root: Path,
    base_url: str = "",
    *,
    as_form: bool = False,
    permit: Access | None = None,
    credential: Credential | None = None,
) -> dict[str, Any]:
    """Authorize an upload, or report that the bytes are already held.

    Returns either ``{"exists": 1}`` or the instructions for sending the file.
    Those come in the shape the client asked for: ``prefix`` and ``suffix`` to
    wrap the file in, which the desktop client reads, or with ``as_form`` --
    ``params=1`` on the request -- the fields of a multipart form, which is what
    the iOS and Android applications ask for and send.
    """
    await _require_attachment(session, item)
    check_file_name(declared["filename"], item)

    if _already_held(root, declared) and await _readable(
        session, library, declared, permit, credential
    ):
        # Someone has already uploaded these exact bytes, so only the metadata
        # needs attaching.
        await attach(session, item, declared)
        item.registered_md5 = declared.get("zip_md5") or declared["md5"]
        item.registered_zip = bool(declared.get("zip_md5"))
        return {"exists": 1}

    upload = StorageUpload(
        key=generate_api_key(),
        item_id=item.id,
        library_id=library.id,
        md5=declared["md5"],
        zip_md5=declared.get("zip_md5"),
        filename=declared["filename"],
        filesize=declared["filesize"],
        mtime=declared["mtime"],
        content_type=declared["content_type"],
        charset=declared["charset"],
    )
    session.add(upload)
    await session.flush()

    # Absolute: the client hands this straight to XMLHttpRequest.open(),
    # which rejects a bare path.
    url = f"{base_url}/storage/upload/{upload.key}"

    if as_form:
        # Upstream fills `params` with the S3 policy fields. Only `key` has
        # a meaning without S3, and pyzotero needs it: it names the object,
        # the digest the bytes are stored under. The receiver ignores it.
        return {"url": url, "params": {"key": stored_digest(upload)}, "uploadKey": upload.key}

    return {
        "url": url,
        "contentType": declared["content_type"] or "application/octet-stream",
        # Upstream fills these with the S3 form envelope. There is none here, so
        # the client sends the file with nothing wrapped around it.
        "prefix": "",
        "suffix": "",
        "uploadKey": upload.key,
    }


def _already_held(root: Path, declared: dict[str, Any]) -> bool:
    """Whether the store holds the file declared, so that it need not be sent.

    Upstream's test (`ItemsController`, "Specified file size incorrect for
    known file"): the digest of the bytes to be sent -- the archive's, for a
    snapshot -- *and* their exact size. Answering ``exists`` hands the file to
    whoever asked, so a digest alone, which another library's metadata may
    have shown somebody, is not enough. Where the size differs the client is
    asked for the bytes rather than refused, as upstream refuses: the bytes
    then prove themselves, and a size that disagrees with a digest's own file
    is a client describing something else.
    """
    path = file_path(root, declared.get("zip_md5") or declared["md5"])
    try:
        if path.stat().st_size != declared["filesize"]:
            return False
    except OSError:
        return False
    return _reuse(path)


def _reuse(path: Path) -> bool:
    """Whether the stored file at ``path`` is there to be reused, keeping it if so.

    Until the request reusing it commits, nothing references the file, and an
    old one looks like an orphan to `storagestats.purge_orphans`: touched, it
    is a file that has just arrived, which the purge leaves alone. One gone
    since it was asked about is not held, and is sent or stored again.
    """
    try:
        os.utime(path)
    except OSError:
        return False
    return True


#: Libraries looked at for a digest beyond the one being written. A file is
#: rarely in more; past this many the client is asked to send it again.
OTHER_LIBRARIES = 50


async def _readable(
    session: AsyncSession,
    library: Library,
    declared: dict[str, Any],
    permit: Access | None,
    credential: Credential | None,
) -> bool:
    """Whether the caller could already download the file declared.

    Upstream answers ``exists`` for any file its store holds, so anybody who
    learnt a digest and its size -- from an attachment they may read without
    file access, or in a group they have left -- could attach the bytes to an
    item of their own and download them. Here the bytes must be registered to
    an attachment the credential may read the file of: in the library being
    written to, or in another of its libraries, such as the one an item was
    copied from. Anywhere else the client is asked to send them, as it would
    be for a new file: the desktop takes either answer.
    """
    digest = declared.get("zip_md5") or declared["md5"]
    if await _readable_in(session, library.id, digest, permit):
        return True
    if credential is None:
        return False

    others = await session.scalars(
        select(Library)
        .where(
            Library.id.in_(
                select(Item.library_id)
                .where(Item.registered_md5 == digest, Item.library_id != library.id)
                .distinct()
            )
        )
        .order_by(Library.id)
        .limit(OTHER_LIBRARIES)
    )
    for other in others:
        access = await get_access(session, other, credential)
        if access.read and access.files and await _readable_in(session, other.id, digest, access):
            return True
    return False


async def _readable_in(
    session: AsyncSession, library_id: int, digest: str, permit: Access | None
) -> bool:
    """Whether an attachment of one library that ``permit`` may read holds ``digest``."""
    statement = select(Item.id).where(Item.library_id == library_id, Item.registered_md5 == digest)
    if permit is not None and not permit.notes:
        statement = statement.where(~note_content())
    if permit is not None and permit.collections is not None:
        statement = statement.where(confined_to_collections(permit.collections))
    return await session.scalar(statement.limit(1)) is not None


async def get_upload(session: AsyncSession, key: str, *, fresh: bool = False) -> StorageUpload:
    """Return an authorized upload by its key.

    ``fresh`` reads the row again even if the session already holds it, which
    is how a registration finds out another one consumed the token meanwhile.
    """
    upload = await session.get(StorageUpload, key, populate_existing=fresh)
    if upload is None:
        raise NotFoundError("Upload not found")
    return upload


def _now() -> datetime:
    """The moment a permission is measured against, in the form the column holds."""
    return datetime.now(UTC).replace(tzinfo=None)


async def authorize_download(
    session: AsyncSession, library: Library, item: Item, md5: str
) -> StorageDownload:
    """Grant permission to fetch this item's file, and return it.

    The caller has already been found allowed to read the library; this turns
    that one answer into something the client can put in a URL, so that the API
    key does not have to go there. What comes back names one file and expires.
    """
    await _forget_spent_downloads(session)
    permission = StorageDownload(
        key=generate_api_key(),
        item_id=item.id,
        library_id=library.id,
        md5=md5,
        expires=_now() + DOWNLOAD_LIFETIME,
    )
    session.add(permission)
    await session.flush()
    return permission


#: How often handing out a download permission also clears the expired ones.
PURGE_INTERVAL_SECONDS = 60

#: When this process last did, by the monotonic clock.
_purged_at = float("-inf")


async def _forget_spent_downloads(session: AsyncSession) -> None:
    """Delete download permissions past their expiry, at most once a minute.

    A sync writes one per file it fetches, and only the retention sweep removed
    them -- which is off unless configured -- so the table grew for as long as
    the instance ran. Done here, in a transaction that is writing anyway, but
    not on every redirect: a sync asks for hundreds.
    """
    global _purged_at
    moment = time.monotonic()
    if moment - _purged_at < PURGE_INTERVAL_SECONDS:
        return
    _purged_at = moment
    await session.execute(delete(StorageDownload).where(StorageDownload.expires < _now()))


async def open_download(session: AsyncSession, key: str) -> StorageDownload:
    """Return a download permission by its key, if it is still good for anything.

    Expired, swept away and never-issued are one answer, because telling them
    apart would say whether a file is there to somebody holding no permission
    at all.

    Spent is not among them: a permission is good until it expires rather than
    for one request. `Zotero.HTTP.download` retries the same URL after a 5xx or
    a dropped connection, and a one-shot permission would turn every such retry
    into a failed sync.
    """
    permission = await session.get(StorageDownload, key)
    if permission is None or permission.expires < _now():
        raise NotFoundError("File not found")
    return permission


async def attach(session: AsyncSession, item: Item, declared: dict[str, Any]) -> None:
    """Record on the item which file is now attached to it."""
    values = {
        "filename": declared["filename"],
        "md5": declared["md5"],
        "mtime": str(declared["mtime"]),
        "contentType": declared["content_type"],
        "charset": declared["charset"],
    }
    existing = {field.field: field for field in item.fields}
    for name, value in values.items():
        if not value and name in ("contentType", "charset"):
            continue
        if name in existing:
            existing[name].value = value
        else:
            item.fields.append(ItemField(field=name, value=value))
    await session.flush()


async def _confirm_stored_file(upload: StorageUpload, root: Path) -> None:
    """Fail unless the store holds the file this upload sent.

    The bytes were checked on the way in and put in place whole, so this is
    about everything that can happen to them afterwards: a store that took a
    write and lost it, which a network or FUSE mount does, and a file that
    went away between the upload and this request. Attaching regardless is
    what makes such a file permanent -- the client records the attachment as
    synced and never offers the bytes again -- so a stored file that is not
    the one that was sent is refused here, and the upload becomes one the
    client repeats on its next sync.

    The file is named by its own digest, so one that does not hash to its name
    is damage, whoever uploaded it, and is removed: `stored_md5` then answers
    ``None``, and the client holding the bytes can send them again.

    The stat is not only a cheaper way to the common answer; it is also what
    keeps a full read off the path when the file is simply gone. The hash
    itself runs in a thread, off the event loop, and the route asks before it
    locks the library, so no other writer waits on it.
    """
    path = file_path(root, stored_digest(upload))
    try:
        described = path.stat()
    except OSError:
        raise InvalidInputError("The uploaded file is no longer in the store") from None

    if described.st_size != upload.filesize:
        _discard(path)
        raise InvalidInputError("The stored file is not the size of the one that was uploaded")

    digest = await asyncio.to_thread(_digest_of, path, described.st_size, described.st_mtime_ns)
    if digest != stored_digest(upload):
        _discard(path)
        raise InvalidInputError("The stored file is not the one that was uploaded")


async def confirm_upload(upload: StorageUpload, item: Item, root: Path) -> None:
    """Fail unless ``upload`` arrived, is for ``item``, and the store still holds it."""
    if not upload.received:
        raise InvalidInputError("Upload has not been received")
    if upload.item_id != item.id:
        raise InvalidInputError("Upload does not belong to this item")
    await _confirm_stored_file(upload, root)


async def register(session: AsyncSession, item: Item, upload: StorageUpload, version: int) -> None:
    """Complete an upload :func:`confirm_upload` accepted, attaching the file to the item."""
    await attach(
        session,
        item,
        {
            "md5": upload.md5,
            "filename": upload.filename,
            "mtime": upload.mtime,
            "content_type": upload.content_type,
            "charset": upload.charset,
        },
    )
    item.version = version
    item.registered_md5 = stored_digest(upload)
    item.registered_zip = upload.zip_md5 is not None
    await session.delete(upload)


async def stored_file(item: Item, root: Path) -> tuple[Path, dict[str, str]]:
    """Return the path of the file attached to ``item`` and its metadata.

    The file an upload registered for it, whatever its ``md5`` field now
    claims. ``md5`` in the metadata returned is the digest of the attachment's
    file: the registered bytes' own, or for a snapshot ZIP the file inside it,
    which the attachment states -- what the client compares its copy against
    and what it has always been sent.
    """
    stored = item.registered_md5
    if not stored:
        raise NotFoundError("Not found")
    values = item.field_values()
    fields = {**values, "md5": (values.get("md5") or stored) if item.registered_zip else stored}

    path = file_path(root, stored)
    if not path.is_file():
        # The row says there is a file but the bytes are gone.
        raise NotFoundError("Not found")
    return path, fields


#: A media type as RFC 9110 spells one: a token, a slash and a token.
_MEDIA_TYPE = re.compile(r"[!#$%&'*+.^_`|~0-9a-z-]+/[!#$%&'*+.^_`|~0-9a-z-]+")

#: A charset name: a token, as every registered name is.
_CHARSET = re.compile(r"[!#$%&'*+.^_`|~0-9a-z-]+")


def served_content_type(fields: dict[str, str], *, charset: bool = True) -> str:
    """Return the ``Content-Type`` to serve an attachment's file with.

    ``contentType`` and ``charset`` are whatever a client wrote, and are stored
    that way so they sync back unchanged. Served, they become a header a browser
    decides by how to show the file, and it does not stop at the first
    semicolon: a comma begins another media type, which it prefers, so
    ``application/pdf;a=,text/html`` would show an HTML file as a page. Only a
    well-formed type and charset are served; anything else is served as
    ``application/octet-stream``, and a malformed charset not at all.

    Args:
        charset: Whether to name the charset, which only showing needs.
    """
    media = fields.get("contentType", "").strip().lower()
    if not _MEDIA_TYPE.fullmatch(media):
        media = "application/octet-stream"
    name = fields.get("charset", "").strip().lower()
    if charset and name and _CHARSET.fullmatch(name):
        return f"{media}; charset={name}"
    return media


#: What every ZIP archive starts with.
_ZIP_MAGIC = b"PK\x03\x04"


@lru_cache(maxsize=1024)
def _digest_of(path: Path, size: int, modified: int) -> str:
    """Return the digest of the bytes at ``path``.

    ``size`` and ``modified`` are not read: they are part of the cache key, so
    that a file replaced on disk is hashed again rather than answered from a
    stale entry.
    """
    digest = hashlib.md5(usedforsecurity=False)
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def starts_like_zip(path: Path) -> bool:
    """Whether the file at ``path`` begins as every ZIP archive does."""
    with path.open("rb") as handle:
        return handle.read(len(_ZIP_MAGIC)) == _ZIP_MAGIC


async def purge_stale_uploads(session: AsyncSession, before: Any) -> int:
    """Delete authorizations nobody finished. Returns how many.

    Whichever half they stopped at. An upload is three requests, and a row
    this old is not one any client is going to come back to: the bytes never
    arrived, or they arrived and the registration never did, or it was refused
    because the store no longer held what was sent. Any bytes left behind are
    an orphan, which `storagestats.purge_orphans` is what removes.
    """
    result = await session.execute(delete(StorageUpload).where(StorageUpload.created < before))
    return getattr(result, "rowcount", 0) or 0
