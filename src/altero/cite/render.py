"""Rendering CSL JSON as a bibliography or a citation.

Upstream posts the CSL JSON to a citation server running citeproc-js and then
re-styles the HTML that comes back. There is no citation server here, so the
same two steps happen in process: :mod:`citeprocx` produces the entries, and
:mod:`altero.cite.layout` adds the markup the reference implementation puts
around them.

A page of a hundred items takes some 30 ms, so :func:`render_entries` and
:func:`render_bibliography` do it on a thread and leave the event loop to other
requests. Any number can run at once: compiled styles and locales never change,
and each call has a document of its own.
"""

import asyncio
import html
import re
from collections.abc import Sequence
from functools import lru_cache
from typing import Any

import citeprocx_locales
import citeprocx_styles
import esjson as json
from citeprocx import CiteprocError, Document, Style

from altero.errors import RequestTooLargeError

from .layout import Layout
from .styles import DEFAULT_LOCALE, DEFAULT_STYLE, style_name

#: A bare URL in rendered output, for `linkwrap`.
_URL = re.compile(r"(?<![\"'>=])\bhttps?://[^\s<>\"']+[^\s<>\"'.,;:)\]]")

#: Text outside of a tag, which is the only place a link may be introduced.
_TEXT_OUTSIDE_TAGS = re.compile(r"(<[^>]*>)|([^<]+)")


@lru_cache(maxsize=32)
def _style(name: str) -> tuple[Style, Layout]:
    """Return the compiled style and its layout, kept for reuse across requests.

    Compiling one takes a few milliseconds and the same handful are asked for
    over and over. A compiled style is at most some 200 kB.
    """
    style = Style.parse(citeprocx_styles.read(name))
    return style, Layout.of(style)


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


def _document(style: Style, locale: str) -> Document:
    """Return an empty document, in English where there is no such locale.

    A style written for one language is rendered in it whatever the request
    asks for, as on zotero.org. Its own words are in that language, and the
    terms and dates would otherwise be in another.
    """
    lang = style.default_locale or locale
    return Document(style, locales=citeprocx_locales.for_style(style, lang), lang=lang)


def _update(document: Document, items: list[dict[str, Any]]) -> None:
    """Put ``items`` into a document and render what they change.

    citeprocx escapes the text of a field, keeping the few tags citeproc-js
    reads as formatting.

    Raises:
        RequestTooLargeError: An item takes more text than citeprocx writes,
            a megabyte for one entry. A style that prints every one of a few
            thousand authors gets there.
    """
    document.add_references(json.dumps([_citable(item) for item in items]))
    if not document:
        for item in items:
            document.append(item["id"])
    try:
        document.update()
    except CiteprocError as error:
        if error.kind != "limit":
            raise
        raise RequestTooLargeError(f"Cannot cite so much text: {error}") from error


def _bibliography(document: Document, style: Style, layout: Layout) -> str:
    """Return a document's bibliography.

    A style that defines none -- some numeric styles do not -- falls back to an
    ordered list of citations, which is what upstream does when the citation
    server returns nothing.
    """
    if style.has_bibliography:
        return layout.wrap([(entry.text, entry.label) for entry in document.bibliography])
    return "<ol>\n\t<li>" + "</li>\n\t<li>".join(document) + "</li>\n</ol>"


def bibliography(
    items: Sequence[dict[str, Any]],
    *,
    style: str = DEFAULT_STYLE,
    locale: str = DEFAULT_LOCALE,
    linkwrap: bool = False,
) -> str:
    """Return ``items`` as one HTML bibliography."""
    if not items:
        return ""
    compiled, layout = _style(style_name(style))
    with _document(compiled, locale) as document:
        _update(document, list(items))
        markup = _bibliography(document, compiled, layout)
    return _linkwrap(markup) if linkwrap else markup


def entries(
    items: Sequence[dict[str, Any]],
    *,
    bib: bool = True,
    cite: bool = True,
    style: str = DEFAULT_STYLE,
    locale: str = DEFAULT_LOCALE,
    linkwrap: bool = False,
) -> list[tuple[str | None, str | None]]:
    """Return each item's own bibliography entry and in-text citation, in order.

    ``None`` stands for whichever of the two was not asked for. The citation is
    in the span upstream wraps it in.
    """
    compiled, layout = _style(style_name(style))
    wrap = _linkwrap if linkwrap else str
    rendered: list[tuple[str | None, str | None]] = []
    # One document for all of them, because opening it takes longer than to
    # render an item. With the same id, each item replaces the one before, so
    # none is told apart from another as in a common bibliography.
    with _document(compiled, locale) as document:
        for item in items:
            _update(document, [{**item, "id": "item"}])
            rendered.append(
                (
                    wrap(_bibliography(document, compiled, layout)) if bib else None,
                    wrap(f"<span>{document[0]}</span>") if cite else None,
                )
            )
    return rendered


def citation(
    item: dict[str, Any],
    *,
    style: str = DEFAULT_STYLE,
    locale: str = DEFAULT_LOCALE,
    linkwrap: bool = False,
) -> str:
    """Return one item's in-text citation."""
    ((_, markup),) = entries([item], bib=False, style=style, locale=locale, linkwrap=linkwrap)
    return markup or ""


async def render_entries(
    items: Sequence[dict[str, Any]],
    *,
    bib: bool = True,
    cite: bool = True,
    style: str = DEFAULT_STYLE,
    locale: str = DEFAULT_LOCALE,
    linkwrap: bool = False,
) -> list[tuple[str | None, str | None]]:
    """Return what :func:`entries` does, without holding up the event loop."""
    return await asyncio.to_thread(
        entries, items, bib=bib, cite=cite, style=style, locale=locale, linkwrap=linkwrap
    )


async def render_bibliography(
    items: Sequence[dict[str, Any]],
    *,
    style: str = DEFAULT_STYLE,
    locale: str = DEFAULT_LOCALE,
    linkwrap: bool = False,
) -> str:
    """Return what :func:`bibliography` does, without holding up the event loop."""
    return await asyncio.to_thread(
        bibliography, items, style=style, locale=locale, linkwrap=linkwrap
    )
