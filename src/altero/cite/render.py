"""Rendering CSL JSON as a bibliography or a citation.

Upstream posts the CSL JSON to a citation server running citeproc-js and then
re-styles the HTML that comes back. There is no citation server here, so the
same two steps happen in process: :mod:`citeprocx` produces the entries, and
:mod:`altero.cite.layout` adds the markup the reference implementation puts
around them.

Rendering runs on a worker thread, which leaves the event loop to other
requests. :func:`render_entries` and :func:`render_bibliography` are the way in;
the functions they wrap are for the worker and for tests.

What comes out is decided entirely by the CSL JSON and the three options, so
it is remembered by exactly those: an item rendered again unchanged is not
rendered again, and an item that changed is different JSON.
"""

import asyncio
import html
import re
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from typing import Any

import citeprocx_locales
import esjson as json
from citeprocx import CiteprocError, Document, Style

from altero.errors import RequestTooLargeError

from .layout import Layout
from .styles import DEFAULT_LOCALE, DEFAULT_STYLE, style_path

#: A bare URL in rendered output, for `linkwrap`.
_URL = re.compile(r"(?<![\"'>=])\bhttps?://[^\s<>\"']+[^\s<>\"'.,;:)\]]")

#: Text outside of a tag, which is the only place a link may be introduced.
_TEXT_OUTSIDE_TAGS = re.compile(r"(<[^>]*>)|([^<]+)")


@lru_cache(maxsize=32)
def _style(path: str) -> tuple[Style, Layout]:
    """Return the compiled style and its layout, kept for reuse across requests.

    Reading them takes a few milliseconds and the same handful are asked for
    over and over. A compiled style is at most some 200 kB.
    """
    return Style.from_path(path), Layout.read(path)


def _linkwrap(markup: str) -> str:
    """Wrap bare URLs in the rendered output in anchors.

    Only text outside tags is touched, so a URL that a style already rendered as
    a link is left as it is.
    """

    def wrap(match: re.Match[str]) -> str:
        if match.group(1) is not None:
            return match.group(1)
        # URLs are found in the text as it reads, not as it is escaped, so an
        # escaped `&` stays inside a link and an escaped `>` ends one.
        text = html.unescape(match.group(2))
        parts, end = [], 0
        for url in _URL.finditer(text):
            address = html.escape(url.group(0), quote=True)
            parts.append(html.escape(text[end : url.start()], quote=False))
            parts.append(f'<a href="{address}">{html.escape(url.group(0), quote=False)}</a>')
            end = url.end()
        if not parts:
            return match.group(2)
        parts.append(html.escape(text[end:], quote=False))
        return "".join(parts)

    return _TEXT_OUTSIDE_TAGS.sub(wrap, markup)


def _citable(item: dict[str, Any]) -> dict[str, Any]:
    """Return an item without a season that has a number in it.

    ``May  -June 2004`` is no season but what was left of a date that could not
    be read. zotero.org's CSL JSON has it, and a citation is better off without.
    """
    return {
        name: {part: text for part, text in value.items() if part != "season"}
        if isinstance(value, dict) and re.search(r"\d", value.get("season", ""))
        else value
        for name, value in item.items()
    }


def _document(style: Style, items: list[dict[str, Any]], locale: str) -> Document:
    """Return a document that cites each of ``items`` once, in their order.

    citeprocx escapes the text of a field, keeping the few tags citeproc-js
    reads as formatting, and renders in English where it has no such locale.

    Raises:
        RequestTooLargeError: An item takes more text than citeprocx writes,
            a megabyte for one entry. A style that prints every one of a few
            thousand authors gets there.
    """
    locales = citeprocx_locales.for_style(style, locale)
    document = Document(style, locales=locales, lang=locale)
    document.add_references(json.dumps([_citable(item) for item in items]))
    for item in items:
        document.append(item["id"])
    try:
        document.update()
    except CiteprocError as error:
        if error.kind != "limit":
            raise
        raise RequestTooLargeError(f"Cannot cite so much text: {error}") from error
    return document


def bibliography(
    items: list[dict[str, Any]],
    *,
    style: str = DEFAULT_STYLE,
    locale: str = DEFAULT_LOCALE,
    linkwrap: bool = False,
) -> str:
    """Return ``items`` as an HTML bibliography.

    A style that defines no bibliography -- some numeric styles do not -- falls
    back to an ordered list of citations, which is what upstream does when the
    citation server returns nothing.
    """
    if not items:
        return ""

    compiled, layout = _style(style_path(style))
    with _document(compiled, items, locale) as document:
        if compiled.has_bibliography:
            markup = layout.wrap([entry.text for entry in document.bibliography])
        else:
            markup = "<ol>\n\t<li>" + "</li>\n\t<li>".join(document) + "</li>\n</ol>"
    return _linkwrap(markup) if linkwrap else markup


def citation(
    item: dict[str, Any],
    *,
    style: str = DEFAULT_STYLE,
    locale: str = DEFAULT_LOCALE,
    linkwrap: bool = False,
) -> str:
    """Return one item's in-text citation, in the span upstream wraps it in."""
    compiled, _ = _style(style_path(style))
    with _document(compiled, [item], locale) as document:
        markup = f"<span>{document[0]}</span>"
    return _linkwrap(markup) if linkwrap else markup


#: The one thread every render runs on. See the module docstring.
_RENDERER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="altero-cite")

#: How many rendered entries are remembered. An entry is a few hundred bytes.
CACHE_SIZE = 4096


@lru_cache(maxsize=CACHE_SIZE)
def _bibliography_of(payload: str, style: str, locale: str, linkwrap: bool) -> str:
    return bibliography(json.loads(payload), style=style, locale=locale, linkwrap=linkwrap)


@lru_cache(maxsize=CACHE_SIZE)
def _citation_of(payload: str, style: str, locale: str, linkwrap: bool) -> str:
    return citation(json.loads(payload), style=style, locale=locale, linkwrap=linkwrap)


def _key(value: Any) -> str:
    """The JSON a render is remembered by: the same item always reads the same."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def _entries(
    payloads: list[str], bib: bool, cite: bool, style: str, locale: str, linkwrap: bool
) -> list[tuple[str | None, str | None]]:
    return [
        (
            _bibliography_of(f"[{payload}]", style, locale, linkwrap) if bib else None,
            _citation_of(payload, style, locale, linkwrap) if cite else None,
        )
        for payload in payloads
    ]


async def render_entries(
    items: Sequence[dict[str, Any]],
    *,
    bib: bool = True,
    cite: bool = True,
    style: str = DEFAULT_STYLE,
    locale: str = DEFAULT_LOCALE,
    linkwrap: bool = False,
) -> list[tuple[str | None, str | None]]:
    """Return each item's own bibliography entry and in-text citation, in order.

    ``None`` stands for whichever of the two was not asked for. One trip to the
    renderer for the lot, so a page of them waits behind no other request's
    renders but its own.
    """
    payloads = [_key(item) for item in items]
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(
        _RENDERER, _entries, payloads, bib, cite, style, locale, linkwrap
    )


async def render_bibliography(
    items: Sequence[dict[str, Any]],
    *,
    style: str = DEFAULT_STYLE,
    locale: str = DEFAULT_LOCALE,
    linkwrap: bool = False,
) -> str:
    """Return ``items`` as one HTML bibliography, as :func:`bibliography` does."""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(
        _RENDERER, _bibliography_of, _key(list(items)), style, locale, linkwrap
    )
