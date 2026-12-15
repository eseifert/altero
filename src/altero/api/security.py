"""What a browser may do with an answer.

One place runs script: the web interface under ``/app``, and only the script it
was built with. Everything else this server says is data -- an attachment, a
bibliography, the API's JSON -- and a browser can be sent to any of it as a
page: a shared link hands out files with no key at all, an API key in the query
string still opens a bibliography, and the web interface opens attachments in
a tab. A page there would run on this origin, beside the session cookie of
whoever opened it, so an HTML file somebody synced into a group could act as
every member who clicked on it.

So every answer outside the interface carries ``sandbox``: whatever it holds
runs no script and belongs to no origin. A PDF is the exception, because a
sandboxed document may not use a plugin and Chrome's PDF viewer is one -- the
reader would see a refusal instead of the paper. PDF viewers run a document's
own script apart from the page, if at all.

The browser interface's own routes under ``/web`` answer its script and the
reader's navigation, never markup: a page that names one as an image or a
stylesheet would have the reader's browser ask it with the session cookie.
Those requests are refused by what the browser says they are for, except an
attachment's file, which the note editor shows as an image.

Plain ASGI, like the other middleware here, so a large download is not relayed
through a memory stream.
"""

import re

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from altero.api.jsonresponse import JSONResponse
from altero.api.spa import MOUNT_PATH

#: The interface's own policy: its script, its styles and its fonts, all from
#: here. Style *attributes* are let in because a note and a bibliography carry
#: them -- colour, alignment, a hanging indent -- and both are cleaned before
#: they are shown; Vue's own style bindings go through the CSSOM, which no
#: policy governs. Images may be inline data, as a pasted image in a note is,
#: and nothing else from elsewhere: a note is somebody else's writing, and a
#: remote image in it would tell its author who read it and when.
INTERFACE_POLICY = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self'",
        "style-src-attr 'unsafe-inline'",
        "img-src 'self' data: blob:",
        "font-src 'self'",
        "connect-src 'self'",
        "worker-src 'self'",
        "manifest-src 'self'",
        "object-src 'none'",
        "base-uri 'none'",
        "frame-ancestors 'none'",
    ]
)

#: Every other answer: a document that runs nothing, has no origin and fetches
#: nothing from elsewhere. A saved web page carries its styles, fonts and images
#: inline, and anything it would fetch instead -- a remote image, a stylesheet --
#: would tell whoever wrote it who opened it and when. Media may come from here,
#: because a browser plays an audio or video file opened in a tab by fetching
#: the file again under that file's own policy.
DATA_POLICY = "; ".join(
    [
        "sandbox",
        "default-src 'none'",
        "img-src data:",
        "style-src 'unsafe-inline' data:",
        "font-src data:",
        "media-src 'self' data:",
    ]
)

#: ``Content-Type`` values the sandbox would stop a browser from showing at all.
#: Matched against the whole header, because a browser reads a comma in it as
#: the start of another media type and takes the last: ``application/pdf;a=,
#: text/html`` is a page.
UNSANDBOXED = re.compile(r"application/pdf(?:\s*;\s*charset=[0-9a-z._-]+)?", re.IGNORECASE)


#: ``Sec-Fetch-Dest`` values that mean markup is loading the address rather than
#: the interface's script fetching it or the reader opening it.
SUBRESOURCES = frozenset(
    {
        "audio",
        "audioworklet",
        "embed",
        "font",
        "image",
        "manifest",
        "object",
        "paintworklet",
        "script",
        "serviceworker",
        "sharedworker",
        "style",
        "track",
        "video",
        "worker",
        "xslt",
    }
)


def _embedded(scope: Scope) -> bool:
    """Whether markup is loading one of the interface's routes."""
    path: str = scope["path"]
    if not path.startswith("/web/") or path.endswith("/file"):
        return False
    return Headers(scope=scope).get("sec-fetch-dest", "") in SUBRESOURCES


def _interface(path: str) -> bool:
    """Whether ``path`` is the interface. The root serves its page too."""
    return path in ("/", MOUNT_PATH) or path.startswith(f"{MOUNT_PATH}/")


class SecurityHeadersMiddleware:
    """Give every response the policy that fits what it is."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        interface = _interface(scope["path"])

        async def secured(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                # A browser guessing that a text file is HTML would undo the rest.
                headers["X-Content-Type-Options"] = "nosniff"
                if interface:
                    headers["Content-Security-Policy"] = INTERFACE_POLICY
                else:
                    # The same URL can return different libraries or account data
                    # depending on a cookie or Zotero-API-Key. Only routes serving
                    # public data (such as schema metadata) opt into caching.
                    headers.setdefault("Cache-Control", "no-store")
                    if not UNSANDBOXED.fullmatch(headers.get("content-type", "").strip()):
                        headers["Content-Security-Policy"] = DATA_POLICY
            await send(message)

        if _embedded(scope):
            refusal = JSONResponse({"detail": "Not loaded as a subresource"}, status_code=403)
            await refusal(scope, receive, secured)
            return
        await self.app(scope, receive, secured)
