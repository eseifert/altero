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
import re
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from functools import lru_cache
from typing import Any

import citeprocx_locales
import citeprocx_styles
import esjson as json
from citeprocx import CiteprocError, Document, Style

from altero.errors import RequestTooLargeError

from .layout import Layout
from .styles import DEFAULT_LOCALE, DEFAULT_STYLE, style_name


@lru_cache(maxsize=32)
def _style(name: str) -> tuple[Style, Layout]:
    """Return the compiled style and its layout, kept for reuse across requests.

    Compiling one takes a few milliseconds and the same handful are asked for
    over and over. A compiled style is at most some 200 kB.
    """
    style = Style.parse(citeprocx_styles.read(name))
    return style, Layout.of(style)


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


def _references(items: Sequence[dict[str, Any]]) -> str:
    """Return items as the CSL JSON that is cited."""
    return json.dumps([_citable(item) for item in items])


def _document(style: Style, locale: str, *, links: bool) -> Document:
    """Return an empty document, in English where there is no such locale.

    A style written for one language is rendered in it whatever the request
    asks for, as on zotero.org. Its own words are in that language, and the
    terms and dates would otherwise be in another.

    ``links`` makes links of the variables ``URL`` and ``DOI``, as upstream
    does for ``linkwrap``, and of ``PMID`` and ``PMCID``.
    """
    lang = style.default_locale or locale
    locales = citeprocx_locales.for_style(style, lang)
    return Document(style, locales=locales, lang=lang, links=links)


@contextmanager
def _refusing_too_much() -> Generator[None]:
    """Blame the request for more text than citeprocx reads or writes.

    Raises:
        RequestTooLargeError: The items have more than 64 MB, or one of them
            takes more than a megabyte. A style that prints every one of a few
            thousand authors gets there.
    """
    try:
        yield
    except CiteprocError as error:
        if error.kind != "limit":
            raise
        raise RequestTooLargeError(f"Cannot cite so much text: {error}") from error


def _list(citations: Sequence[str]) -> str:
    """Return the bibliography of a style that defines none.

    Some numeric styles do not. Upstream falls back to an ordered list of
    citations when the citation server returns nothing.
    """
    return "<ol>\n\t<li>" + "</li>\n\t<li>".join(citations) + "</li>\n</ol>"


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
    with _document(compiled, locale, links=linkwrap) as document, _refusing_too_much():
        document.add_references(_references(items))
        for item in items:
            document.append(item["id"])
        document.update()
        if not compiled.has_bibliography:
            return _list(document)
        return layout.wrap([(entry.text, entry.label) for entry in document.bibliography])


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
    rendered: list[tuple[str | None, str | None]] = []
    # One document for all of them, because opening it takes longer than to
    # render an item. With the same id, each item replaces the one before, so
    # none is told apart from another as in a common bibliography.
    with _document(compiled, locale, links=linkwrap) as document, _refusing_too_much():
        for item in items:
            document.add_references(_references([{**item, "id": "item"}]))
            if not document:
                document.append("item")
            document.update()
            entry = (
                layout.wrap([(entry.text, entry.label) for entry in document.bibliography])
                if compiled.has_bibliography
                else _list(document)
            )
            rendered.append(
                (entry if bib else None, f"<span>{document[0]}</span>" if cite else None)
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
