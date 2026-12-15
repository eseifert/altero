"""``HEAD`` on the v3 API, answered as the ``GET`` it stands for.

Upstream accepts ``HEAD`` for items, collections, saved searches, tags and
groups and answers with the headers a ``GET`` would carry -- the library
version, the number of results, the links between pages -- and no body. The
routes here declare ``GET`` alone, so the request is handled as one and the
body is dropped on the way out. The web interface keeps to its own methods.

Plain ASGI, like the other middleware here.
"""

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from altero.api.errors import WEB_PREFIX
from altero.api.spa import MOUNT_PATH


class HeadMiddleware:
    """Answer ``HEAD`` with what ``GET`` would, less its body."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path: str = scope.get("path", "")
        if (
            scope["type"] != "http"
            or scope["method"] != "HEAD"
            or path.startswith((WEB_PREFIX, MOUNT_PATH))
        ):
            await self.app(scope, receive, send)
            return

        async def headers_only(message: Message) -> None:
            if message["type"] == "http.response.body":
                # Only the last part ends the response; the rest are dropped.
                if message.get("more_body", False):
                    return
                message = {"type": "http.response.body", "body": b"", "more_body": False}
            await send(message)

        await self.app({**scope, "method": "GET"}, receive, headers_only)
