"""Serving an attachment's stored bytes, as a page or as a download.

One definition for the v3 ``file/view`` route and the browser's three file
routes, so they cannot come to disagree about what a stored file is.

Most attachments are stored as they are. A snapshot is stored as the ZIP its
client uploaded, around the page and whatever the page needs, and the archive
is not the page: served under the page's content type it is a page of
``PK\\x03\\x04`` and binary. So, as upstream does (``getTemporaryURL`` asks its
file proxy for the main file when ``zip`` is set), viewing one serves the
attachment's file out of the archive, and downloading one serves the archive
itself, as what it is.
"""

import asyncio
import zipfile
import zlib
from collections.abc import AsyncIterator
from contextlib import ExitStack
from pathlib import Path
from typing import IO, BinaryIO

from starlette.responses import FileResponse, Response, StreamingResponse

from altero.errors import NotFoundError
from altero.models import Item
from altero.services import storage

#: How much of an archived file is inflated at a time.
CHUNK = 1024 * 1024


async def attachment_response(item: Item, root: Path, *, download: bool = False) -> Response:
    """Return the bytes attached to ``item``, for viewing or for saving.

    Raises:
        NotFoundError: If the item has no stored file, or a snapshot's archive
            does not hold the file the attachment names.
    """
    path, fields = await storage.stored_file(item, root)
    if item.registered_zip:
        if download:
            return FileResponse(path, media_type="application/zip", filename=f"{item.key}.zip")
        return await _archived(path, fields)
    return FileResponse(
        path,
        media_type=storage.served_content_type(fields, charset=not download),
        filename=(fields.get("filename") or item.key) if download else None,
    )


#: The largest directory an archive may have for its page to be read out of
#: it. zipfile reads all of it, building an object per entry, before it can
#: find one, and does so again on every view: a million empty entries took 21
#: seconds and a gigabyte, at the request of anybody a snapshot was shared
#: with. A snapshot's directory -- the page and what it uses -- is some tens of
#: kilobytes; one this size lists thousands of files.
DIRECTORY_BYTES = 1024 * 1024


class _Sprawling(Exception):
    """The archive's directory is larger than :data:`DIRECTORY_BYTES`."""


class _Bounded:
    """An archive's file, which zipfile may not read more of at once than ``limit``.

    It reads the directory in one piece of the size the archive declares, so
    holding every read to the limit while it opens the archive keeps it from
    reading a larger one; the limit is lifted once it is open, for the page.
    """

    def __init__(self, raw: BinaryIO, limit: int) -> None:
        self.raw = raw
        self.limit: int | None = limit

    def read(self, size: int = -1) -> bytes:
        if self.limit is not None and not 0 <= size <= self.limit:
            raise _Sprawling
        return self.raw.read(size)

    def seek(self, offset: int, whence: int = 0) -> int:
        return self.raw.seek(offset, whence)

    def tell(self) -> int:
        return self.raw.tell()

    def seekable(self) -> bool:
        return True


#: What reading a snapshot's page out of its archive raises when the bytes are
#: no archive, or not one zipfile can read: a ``zipMD5`` says nothing about the
#: bytes it names, a damaged entry, an unknown method or a cipher.
_UNREADABLE = (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, NotImplementedError)


def _open_page(path: Path, name: str) -> tuple[ExitStack, zipfile.ZipInfo, IO[bytes]]:
    """Open the archive at ``path`` and the entry ``name`` in it, for reading.

    Returns what closes them both, the entry, and its bytes.

    Raises:
        NotFoundError: If the archive does not hold the entry, or cannot be read.
    """
    with ExitStack() as opened:
        bounded = _Bounded(opened.enter_context(path.open("rb")), DIRECTORY_BYTES)
        try:
            bundle = opened.enter_context(zipfile.ZipFile(bounded))
            bounded.limit = None
            member = bundle.getinfo(name)
            # Opened here rather than once the response has started: an entry
            # zipfile cannot read is then a 404, not a response cut off.
            source = opened.enter_context(bundle.open(member))
        except (KeyError, _Sprawling, *_UNREADABLE):
            raise NotFoundError("Not found") from None
        return opened.pop_all(), member, source


async def _archived(path: Path, fields: dict[str, str]) -> Response:
    """Stream the attachment's own file out of its snapshot archive."""
    opened, member, source = await asyncio.to_thread(_open_page, path, fields.get("filename") or "")

    async def body() -> AsyncIterator[bytes]:
        try:
            while chunk := await asyncio.to_thread(source.read, CHUNK):
                yield chunk
        finally:
            opened.close()

    return StreamingResponse(
        body(),
        media_type=storage.served_content_type(fields),
        headers={"Content-Length": str(member.file_size)},
    )
