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
from pathlib import Path
from typing import IO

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


#: What reading a snapshot's page out of its archive raises when the bytes are
#: no archive, or not one zipfile can read: a ``zipMD5`` says nothing about the
#: bytes it names, a damaged entry, an unknown method or a cipher.
_UNREADABLE = (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, NotImplementedError)


def _open_page(path: Path, name: str) -> tuple[zipfile.ZipFile, zipfile.ZipInfo, IO[bytes]]:
    """Open the archive at ``path`` and the entry ``name`` in it, for reading.

    Raises:
        NotFoundError: If the archive does not hold the entry, or cannot be read.
    """
    try:
        bundle = zipfile.ZipFile(path)
    except _UNREADABLE:
        raise NotFoundError("Not found") from None
    try:
        member = bundle.getinfo(name)
        # Opened here rather than once the response has started: an entry
        # zipfile cannot read is then a 404, not a response cut off.
        return bundle, member, bundle.open(member)
    except (KeyError, *_UNREADABLE):
        bundle.close()
        raise NotFoundError("Not found") from None


async def _archived(path: Path, fields: dict[str, str]) -> Response:
    """Stream the attachment's own file out of its snapshot archive."""
    bundle, member, source = await asyncio.to_thread(_open_page, path, fields.get("filename") or "")

    async def body() -> AsyncIterator[bytes]:
        try:
            while chunk := await asyncio.to_thread(source.read, CHUNK):
                yield chunk
        finally:
            source.close()
            bundle.close()

    return StreamingResponse(
        body(),
        media_type=storage.served_content_type(fields),
        headers={"Content-Length": str(member.file_size)},
    )
