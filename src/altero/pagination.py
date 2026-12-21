"""Result pagination and the ``Link`` response header."""

from collections.abc import Iterable, Sequence
from urllib.parse import urlencode

#: Number of results returned when the client does not ask for a specific count.
DEFAULT_LIMIT = 25

#: Largest number of results the server will return in one response.
MAX_LIMIT = 100

#: Smallest number of results the server will return in one response.
MIN_LIMIT = 1

#: Sentinel meaning "return every result". The ``keys`` and ``versions`` formats
#: use it, because clients page through neither: the desktop application asks
#: for the whole of ``format=versions`` when working out what to sync.
UNLIMITED = 0


def clamp_limit(
    limit: int | None,
    *,
    maximum: int = MAX_LIMIT,
    default: int = DEFAULT_LIMIT,
) -> int:
    """Return a usable page size for a client-supplied ``limit``.

    Follows the reference implementation: a value above the maximum is clamped
    rather than rejected, and a value of zero or less falls back to the default
    instead of being treated as an error or as a single result.

    Args:
        maximum: Largest page size, or ``UNLIMITED`` to impose none.
        default: Page size used when the client supplies nothing usable.

    Returns:
        The page size, or :data:`UNLIMITED` when every result should be returned.
    """
    if limit is None:
        return default
    if maximum and limit > maximum:
        return maximum
    if limit <= 0:
        return default
    return limit


def without_key(query: Iterable[tuple[str, str]]) -> list[tuple[str, str]]:
    """Return ``query`` without the API key, which a request may carry in ``key``.

    A link is copied, stored in a feed reader and written to logs. Upstream
    leaves the key out of its links as well.
    """
    return [(name, value) for name, value in query if name != "key"]


def self_url(url: str, query: Sequence[tuple[str, str]]) -> str:
    """Return a request's own ``url`` without its API key."""
    kept = without_key(query)
    if len(kept) == len(query):
        return url
    base = url.partition("?")[0]
    return f"{base}?{urlencode(kept)}" if kept else base


def _page_url(base_url: str, query: Sequence[tuple[str, str]], start: int, limit: int) -> str:
    """Return ``base_url`` with ``start`` and ``limit`` replaced, other parameters kept."""
    preserved = [
        (name, value) for name, value in without_key(query) if name not in {"start", "limit"}
    ]
    params: list[tuple[str, object]] = [*preserved, ("limit", limit)]
    # Upstream writes `?limit=2` rather than `?limit=2&start=0` for the first page.
    if start:
        params.append(("start", start))
    return f"{base_url}?{urlencode(params)}"


def build_page_links(
    base_url: str,
    query: Sequence[tuple[str, str]],
    start: int,
    limit: int,
    total: int,
) -> dict[str, str]:
    """Return the ``rel`` links describing the result set around the current page.

    Backward links are omitted on the first page and forward links on the last,
    matching the API's behaviour.

    Args:
        base_url: Request URL without its query string.
        query: The request's query parameters as pairs, so that repeated
            parameters such as ``tag`` survive into the generated links.
        start: Index of the first result on the current page.
        limit: Page size.
        total: Total number of matching results.
    """
    links: dict[str, str] = {}

    # An unlimited response is a single page, so there is nothing to link to.
    if limit == UNLIMITED:
        return links

    if start > 0:
        links["first"] = _page_url(base_url, query, 0, limit)
        links["prev"] = _page_url(base_url, query, max(0, start - limit), limit)

    if total > 0 and start + limit < total:
        links["next"] = _page_url(base_url, query, start + limit, limit)
        # Start index of the final page, which may hold fewer than `limit` results.
        links["last"] = _page_url(base_url, query, ((total - 1) // limit) * limit, limit)

    return links


def format_link_header(links: dict[str, str]) -> str:
    """Render ``links`` as an RFC 8288 ``Link`` header value."""
    return ", ".join(f'<{url}>; rel="{rel}"' for rel, url in links.items())
