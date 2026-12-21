"""How much of a request body is read at all.

FastAPI reads a body into the model a route declares before it resolves the
route's dependencies, authentication among them, and Starlette spools a form's
files to disk the same way. So without a limit of its own, a request anybody
can send -- to the sign-in form, say -- could fill memory or disk before it was
refused for carrying no credential: 150 MB sent there took 680 MB.

Each body is held to what its route can need, counted as it arrives rather
than taken from ``Content-Length``, which a client may leave out or understate.
A compressed body is counted as it arrives too, and decompression holds what it
inflates to to the same limit. Plain ASGI, so an upload of a gigabyte still
streams through untouched.
"""

import re

from starlette.requests import ClientDisconnect
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

#: The browser interface's JSON. Its largest write is a note, which upstream
#: holds to 500,000 characters: a few megabytes once encoded.
WEB_BYTES = 8 * 1024 * 1024

#: An OAuth request is a handful of form fields.
OAUTH_BYTES = 64 * 1024

#: What signs somebody in, registers them or follows an emailed link: a few
#: form fields as JSON, from anybody at all. The largest is a passkey's answer.
PUBLIC_BYTES = 64 * 1024

#: Everything else, which is the v3 API. The desktop's largest write is a batch
#: of 50 notes at that limit, the same ceiling a compressed body is held to.
API_BYTES = 128 * 1024 * 1024

#: What a form wraps around an uploaded file, beyond the file itself.
UPLOAD_OVERHEAD = 1024 * 1024

#: Routes that take a file, and enforce the upload limit on it themselves.
_UPLOADS = re.compile(
    r"/storage/upload/[^/]+"
    r"|/web/libraries/\d+/items/[^/]+/file"
    r"|/web/libraries/\d+/attachments"
)

#: Routes answering before anybody has signed in. A SAML response is posted to
#: one too, and is no such small thing: it lists the groups somebody is in.
_PUBLIC = re.compile(
    r"/keys/sessions"
    r"|/web/auth/(?!saml/).*"
    r"|/web/(?:registration|link|invitations/token)(?:/.*)?"
)

#: Routes not limited here. An archive holds a whole library and is read only
#: once the session sending it has been checked; see ``webtransfer``.
_UNLIMITED = re.compile(r"/web/libraries/\d+/archive")


def is_upload(path: str) -> bool:
    """Whether ``path`` takes a file, read as it arrives rather than whole."""
    return _UPLOADS.fullmatch(path) is not None


def route_limit(path: str, upload_bytes: int) -> int | None:
    """Return the most ``path`` may be sent, or ``None`` for no limit here.

    Also what a compressed body may inflate to, which
    :class:`~altero.api.compression.DecompressionMiddleware` asks here: counted
    as it arrives, a compressed body is held only to its compressed size.
    """
    if _UNLIMITED.fullmatch(path):
        return None
    if is_upload(path):
        return upload_bytes + UPLOAD_OVERHEAD
    if path.startswith("/oauth/"):
        return OAUTH_BYTES
    if _PUBLIC.fullmatch(path.rstrip("/")):
        return PUBLIC_BYTES
    if path.startswith("/web/"):
        return WEB_BYTES
    return API_BYTES


class BodyLimitMiddleware:
    """Refuse a body larger than its route can need, before it is all read."""

    def __init__(self, app: ASGIApp, upload_bytes: int) -> None:
        self.app = app
        self.upload_bytes = upload_bytes

    def limit(self, path: str) -> int | None:
        """Return the most ``path`` may be sent, or ``None`` for no limit here."""
        return route_limit(path, self.upload_bytes)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or (limit := self.limit(scope["path"])) is None:
            await self.app(scope, receive, send)
            return

        refusal = PlainTextResponse(f"Request body is larger than {limit} bytes", status_code=413)
        declared = dict(scope["headers"]).get(b"content-length", b"")
        if declared.isdigit() and len(declared) < 20 and int(declared) > limit:
            await refusal(scope, receive, send)
            return

        received = 0
        started = False
        over = False
        replaced = False

        async def counted() -> Message:
            # Past the limit the answer is given here and the application is
            # told the client went away, which every reader of a body already
            # handles. Raising would not do: FastAPI turns whatever fails while
            # it reads a body into a 400 of its own.
            nonlocal received, over, replaced
            if over:
                return {"type": "http.disconnect"}
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    over = True
                    if not started:
                        replaced = True
                        await refusal(scope, receive, send)
                    return {"type": "http.disconnect"}
            return message

        async def tracked(message: Message) -> None:
            nonlocal started
            if replaced:
                return  # the refusal has been sent in its place
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, counted, tracked)
        except ClientDisconnect:
            # A route reading the body itself meets the disconnect it was
            # handed; the refusal has already answered for it.
            if not replaced:
                raise
