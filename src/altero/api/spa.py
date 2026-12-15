"""Serving the built web interface.

Mounted under ``/app`` and nowhere else. The v3 API owns the root namespace --
``/users``, ``/groups``, ``/items``, ``/keys`` and the rest -- so a catch-all at
``/`` would shadow it, and a client asking for an item it is entitled to would
be handed an HTML page instead.

Within ``/app`` the router is the browser's, so any path that is not a built
file has to return ``index.html`` and let the application work out what it
means. Without that, reloading the page on /app/sign-in is a 404.
"""

import asyncio
import mimetypes
import stat
from pathlib import Path

from fastapi import FastAPI
from starlette.datastructures import Headers
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import FileResponse, PlainTextResponse, Response
from starlette.staticfiles import StaticFiles

#: Where `npm run build` puts its output, inside the installed package.
STATIC_ROOT = Path(__file__).resolve().parent.parent / "web" / "static"

#: Path prefix the interface is served under.
MOUNT_PATH = "/app"


def is_built(root: Path | None = None) -> bool:
    """Return whether there is a built interface to serve."""
    return ((root or STATIC_ROOT) / "index.html").is_file()


#: How long a fingerprinted asset may be kept. Its name changes when its
#: contents do, so there is nothing to come back and check for.
ASSET_CACHE = "public, max-age=31536000, immutable"


#: Files at the top of the build that a browser must ask about on every visit:
#: the service worker, whose bytes changing is how a deploy reaches an installed
#: application, and the manifest it was installed from. Neither is fingerprinted,
#: so neither may be kept the way an asset is.
REVALIDATED = {"sw.js", "manifest.webmanifest"}

#: Not in every system's MIME table, and a manifest sent as a download is ignored.
mimetypes.add_type("application/manifest+json", ".webmanifest")

#: Precompressed copies the build writes beside an asset, best first: the
#: ``Content-Encoding`` each is sent with, and the suffix it is stored under.
PRECOMPRESSED = (("br", ".br"), ("gzip", ".gz"))


def _accepted(header: str) -> set[str]:
    """The content codings an ``Accept-Encoding`` header admits.

    A coding listed with ``q=0`` is one the client refuses, not one it lists
    last, so it is left out.
    """
    accepted = set()
    for entry in header.split(","):
        coding, _, parameters = entry.strip().partition(";")
        quality = parameters.strip().removeprefix("q=").strip()
        try:
            refused = parameters.strip().startswith("q=") and float(quality) == 0
        except ValueError:
            refused = False
        if coding and not refused:
            accepted.add(coding.strip().lower())
    return accepted


class SinglePageApp(StaticFiles):
    """Static files, falling back to ``index.html`` for unknown paths.

    Only for paths the browser could have routed to. A missing asset stays a
    404: answering with HTML would make a mistyped script URL look like a
    working page that silently does nothing.
    """

    async def get_response(self, path: str, scope) -> Response:  # type: ignore[no-untyped-def]
        if scope["method"] in ("GET", "HEAD") and path.startswith("assets/"):
            response = await self._compressed(path, scope)
            if response is not None:
                return response
        try:
            response = await super().get_response(path, scope)
        except HTTPException as missing:
            # StaticFiles raises rather than returning the 404, so this has to
            # be caught: checking the returned status never fires.
            if missing.status_code != 404 or "." in Path(path).name:
                raise
            path = "index.html"
            response = await super().get_response(path, scope)

        # Everything under assets/ carries a hash of its contents in its name,
        # so it can be kept for good. Reading a Japanese library pulls some
        # thirty font subsets; without this each one is asked about again on
        # every page load, only to be told it has not changed. index.html is
        # deliberately not in here: it is what names the current assets, and a
        # browser left to guess how long to keep it would hold a deploy -- a
        # security fix included -- back for days. It is the build's one page,
        # whichever route asked for it.
        if response.status_code == 200 and response.media_type == "text/html":
            response.headers["cache-control"] = "no-cache"
        if path in REVALIDATED and response.status_code == 200:
            response.headers["cache-control"] = "no-cache"
        if path.startswith("assets/") and response.status_code == 200:
            response.headers["cache-control"] = ASSET_CACHE
            # The same URL answers differently by encoding, so a cache in
            # between must not hand one browser's answer to another.
            response.headers["vary"] = "Accept-Encoding"
        return response

    async def _compressed(self, path: str, scope) -> Response | None:  # type: ignore[no-untyped-def]
        """The precompressed copy of an asset this browser accepts, if the build wrote one.

        Written once, at build time, rather than compressed per request by a
        middleware -- which would also have compressed the API's responses and
        ``/web``'s JSON beside the cookies.
        """
        accepted = _accepted(Headers(scope=scope).get("accept-encoding", ""))
        for coding, suffix in PRECOMPRESSED:
            if coding not in accepted:
                continue
            full_path, stat_result = await asyncio.to_thread(self.lookup_path, path + suffix)
            if stat_result is None or not stat.S_ISREG(stat_result.st_mode):
                continue
            response = self.file_response(full_path, stat_result, scope)
            media_type = mimetypes.guess_type(path)[0] or "application/octet-stream"
            if media_type.startswith("text/"):
                media_type += "; charset=utf-8"
            response.headers["content-type"] = media_type
            response.headers["content-encoding"] = coding
            response.headers["vary"] = "Accept-Encoding"
            response.headers["cache-control"] = ASSET_CACHE
            return response
        return None


def mount_web_interface(app: FastAPI, root: Path | None = None) -> bool:
    """Serve the built interface under ``/app``, if it has been built.

    Returns whether anything was mounted. A source checkout that has not run
    the frontend build is a normal state -- the API is entirely usable without
    it -- so this says so rather than failing to start.
    """
    static_root = root or STATIC_ROOT

    if not is_built(static_root):

        @app.get(MOUNT_PATH, include_in_schema=False)
        @app.get(f"{MOUNT_PATH}/{{path:path}}", include_in_schema=False)
        async def _unbuilt(request: Request, path: str = "") -> Response:
            return PlainTextResponse(
                "The web interface has not been built. Run `npm install && npm run build` "
                "in web/, or use an image built by docker/Dockerfile.",
                status_code=503,
            )

        return False

    @app.get("/", include_in_schema=False)
    async def _root() -> Response:
        """Send a browser at the root to the interface.

        A redirect rather than serving the page here, so that the root keeps
        belonging to the API and only this one method is spent on it.
        """
        return FileResponse(static_root / "index.html", headers={"Cache-Control": "no-cache"})

    app.mount(MOUNT_PATH, SinglePageApp(directory=static_root, html=True), name="web")
    return True
