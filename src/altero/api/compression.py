"""Transparent decompression of compressed request bodies.

The desktop client gzips its full-text uploads, announcing it with
``Content-Encoding: gzip``. Without this the body reaches the JSON parser still
compressed and fails on the second byte of the gzip magic number.

This runs before anybody is authenticated, so what it reads and what it inflates
are both bounded: a few hundred kilobytes of gzip would otherwise become
gigabytes in memory at the request of anybody who can reach the port.
"""

import asyncio
import re
import zlib

from starlette.datastructures import Headers
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from altero.api import bodylimit

#: Encodings understood on the way in.
SUPPORTED = {"gzip", "deflate"}

#: The most a compressed body may hold, and the most it may inflate to. The
#: client compresses every write of any size, and the largest it can send is a
#: batch of 50 notes at upstream's 500,000 characters each -- about 100 MB at
#: four bytes a character. Read at call time, so a test can lower it.
MAX_BODY_BYTES = 128 * 1024 * 1024

#: ``wbits`` for a gzip stream; plain zlib's default reads ``deflate``.
_WBITS = {"gzip": 16 + zlib.MAX_WBITS, "deflate": zlib.MAX_WBITS}

#: The most gzip members one body may concatenate. The desktop sends one; a
#: body of thousands of empty members is work for nothing.
MAX_MEMBERS = 64

#: How much compressed input is handed to zlib at once. zlib copies whatever
#: follows the end of a member into ``unused_data``; given the whole rest of the
#: body each time, a body of many members was copied once per member.
_CHUNK = 64 * 1024

#: The zero bytes that may pad a member, matched in place rather than copied.
_PADDING = re.compile(rb"\0*")


class _TooLarge(Exception):
    """The body inflates past :data:`MAX_BODY_BYTES`."""


def _decompress(body: bytes, encoding: str, limit: int) -> bytes | None:
    """Return the decompressed body, or ``None`` if it does not decompress.

    Raises:
        _TooLarge: If the body inflates to more than ``limit`` bytes. It stops
            there rather than inflating the rest to find out how much more.
    """
    if not body and encoding == "gzip":
        return b""  # as `gzip.decompress` reads it

    chunks: list[bytes] = []
    size = 0
    view = memoryview(body)
    offset = 0
    members = 0
    try:
        while True:
            members += 1
            if members > MAX_MEMBERS:
                return None
            decompressor = zlib.decompressobj(_WBITS[encoding])
            while not decompressor.eof:
                piece = view[offset : offset + _CHUNK]
                if not piece:
                    return None  # truncated
                # One byte past the limit is enough to know it was passed.
                chunk = decompressor.decompress(piece, limit - size + 1)
                size += len(chunk)
                if size > limit:
                    raise _TooLarge
                chunks.append(chunk)
                offset += len(piece) - len(decompressor.unused_data)
            # What `gzip.decompress` and `zlib.decompress` accept, these accept:
            # concatenated gzip members are one stream and zero bytes after one
            # are padding, while whatever follows a zlib stream is ignored.
            if encoding != "gzip":
                break
            match = _PADDING.match(body, offset)
            assert match is not None
            offset = match.end()
            if offset >= len(body):
                break
    except zlib.error:
        return None
    return b"".join(chunks)


async def _refuse(scope: Scope, receive: Receive, send: Send, status: int, text: str) -> None:
    """Answer for ourselves: this runs outside the exception handlers."""
    await PlainTextResponse(text, status_code=status)(scope, receive, send)


class DecompressionMiddleware:
    """Decompress a request body before anything downstream reads it."""

    def __init__(self, app: ASGIApp, upload_bytes: int) -> None:
        self.app = app
        self.upload_bytes = upload_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        encoding = headers.get("content-encoding", "").lower().strip()
        if encoding not in SUPPORTED:
            await self.app(scope, receive, send)
            return

        path = scope["path"]
        if bodylimit.is_upload(path):
            # Inflating holds the whole body in memory, which a file of up to
            # the upload limit must never be. No client compresses one.
            await _refuse(scope, receive, send, 415, "File uploads cannot be compressed")
            return

        # The route's own limit, which counted only the compressed bytes, holds
        # for what they inflate to as well.
        route = bodylimit.route_limit(path, self.upload_bytes)
        limit = MAX_BODY_BYTES if route is None else min(MAX_BODY_BYTES, route)
        too_large = f"Request body is larger than {limit} bytes"
        declared = headers.get("content-length", "")
        if declared.isascii() and declared.isdigit():
            # Compare magnitudes without converting an unbounded header to int.
            digits = declared.lstrip("0")
            maximum = str(limit)
            oversized = (len(digits), digits) > (len(maximum), maximum)
        else:
            oversized = False
        if oversized:
            await _refuse(scope, receive, send, 413, too_large)
            return

        # The body has to be read whole to decompress it, so it is replayed to
        # the application as a single message.
        chunks: list[bytes] = []
        received = 0
        more = True
        while more:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            received += len(chunk)
            if received > limit:
                await _refuse(scope, receive, send, 413, too_large)
                return
            chunks.append(chunk)
            more = message.get("more_body", False)

        try:
            # Off the event loop: inflating a large body takes long enough to
            # hold up every other request this process is serving.
            body = await asyncio.to_thread(_decompress, b"".join(chunks), encoding, limit)
        except _TooLarge:
            await _refuse(scope, receive, send, 413, too_large)
            return
        if body is None:
            await _refuse(scope, receive, send, 400, f"Request body is not valid {encoding} data")
            return

        scope = dict(scope)
        scope["headers"] = [
            (key, value)
            for key, value in scope["headers"]
            if key.lower() not in (b"content-encoding", b"content-length")
        ] + [(b"content-length", str(len(body)).encode())]

        sent = False

        async def replay() -> Message:
            nonlocal sent
            if sent:
                return {"type": "http.disconnect"}
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}

        await self.app(scope, replay, send)
