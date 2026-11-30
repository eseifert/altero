"""Whether a cookie set on this response may be marked ``Secure``.

From the scheme the request arrived on, so a developer on plain http can still
sign in -- a Secure cookie sent over http is discarded. But also from the
configured public address, when the request is for its host: behind a TLS proxy
whose forwarded headers altero was not told to trust, every request looks like
plain http, and the session cookie went out without the flag, to be sent along
with any plain-http request to the host. The proxy passes the external host on,
as the deployment guide asks, so it is how such a request is recognised.
"""

from urllib.parse import urlsplit

from starlette.requests import Request


def secure(request: Request) -> bool:
    """Return whether cookies on the response to ``request`` should be Secure."""
    if request.url.scheme == "https":
        return True
    app = request.scope.get("app")
    settings = getattr(getattr(app, "state", None), "settings", None)
    public = urlsplit(str(getattr(settings, "public_url", None) or ""))
    return public.scheme == "https" and request.url.hostname == public.hostname
