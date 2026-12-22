"""Dates as citeproc-js prints them, where citeproc-py does otherwise.

Zotero cites with citeproc-js. Four things differ in citeproc-py 0.13.2, and a
date anybody can type meets each of them:

- a range within one year loses the year, or fails to render at all;
- a range repeats the era, and keeps the text a style puts after the day in the
  middle of it: ``01,-04, May 2021``;
- a season given as a word is dropped, and fails in a style that prints months
  as numbers;
- a date given as text is printed once for every part of the date a style
  prints, so APA cites a magazine article as ``(forthcoming, forthcoming)``.

:func:`install` corrects the methods responsible. A release that fixes them
makes this module unnecessary.
"""

import re
from functools import lru_cache
from typing import Any

_PARTS = ("year", "month", "day")


@lru_cache(maxsize=1)
def install() -> None:
    """Correct citeproc-py's date rendering, once.

    Importing citeproc is slow, so this waits for the first render.
    """
    from citeproc.model import Date, Date_Part
    from citeproc.source import Date as SourceDate

    date_process = Date.process
    date_parts = Date.parts
    part_process = Date_Part.process

    def process_date(self: Any, item: Any, variable: Any = None, *args: Any, **options: Any) -> Any:
        name = (variable or self.get("variable")).replace("-", "_")
        if name in item.reference and _is_text(item.reference[name]) and "year" not in _shown(self):
            return None
        return date_process(self, item, variable, *args, **options)

    def parts(self: Any, date: Any, show_parts: Any, *args: Any, **options: Any) -> Any:
        season = date.get("season")
        # citeproc-js gives a season beside its year only. Text with a number in
        # it is no season but what was left of a date that could not be read.
        if isinstance(season, str) and (
            "year" not in _names(self, show_parts) or re.search(r"\d", season)
        ):
            date = SourceDate(**{name: value for name, value in date.items() if name != "season"})
        return date_parts(self, date, show_parts, *args, **options)

    def process_part(self: Any, date: Any, context: Any = None) -> Any:
        season = date.get("season")
        if self.get("name") == "month" and "month" not in date and isinstance(season, str):
            return season if self.get("form", "long") in ("long", "short") else None
        return part_process(self, date, context)

    Date.process = process_date
    Date.parts = parts
    Date.render_date_range = _render_range
    Date_Part.process = process_part


def _is_text(date: Any) -> bool:
    from citeproc.source import LiteralDate

    return isinstance(date, LiteralDate)


def _shown(element: Any) -> tuple[str, ...]:
    """Return the parts of a date a style's ``cs:date`` prints."""
    if element.get("form") is not None and not element.is_locale_date():
        return tuple(element.get("date-parts", "year-month-day").split("-"))
    return tuple(child.get("name") for child in element.iterchildren())


def _names(element: Any, show_parts: Any) -> list[str]:
    """Return the parts a ``cs:date`` prints, in its order."""
    names = [child.get("name") for child in element.iterchildren()]
    return [name for name in names if name in (show_parts or _PARTS)]


def _render_range(
    self: Any,
    date_range: Any,
    show_parts: Any = None,
    context: Any = None,
    year_suffix: Any = None,
    item: Any = None,
) -> Any:
    """Return a range with what both dates share printed once.

    Everything from the largest part that differs downwards is given for both
    dates: ``May 1-4, 2021``, ``May 30-June 2, 2004``, ``Dec. 2021-Jan. 2022``.
    """
    begin, end = date_range.begin, date_range.end
    names = _names(self, show_parts)
    differing = next((part for part in _PARTS if begin.get(part) != end.get(part)), "day")
    varying = _PARTS[_PARTS.index(differing) :]
    places = [
        place
        for place, name in enumerate(names)
        if name in varying and (name in begin or name in end)
    ]
    if not places or any((name in begin) != (name in end) for name in names):
        # A style that prints none of the parts that differ, or a month given
        # for one of the dates only.
        return self.render_single_date(begin, show_parts, context, year_suffix, item)
    first, last = places[0], places[-1] + 1
    run = [name for name in names[first:last] if name in begin]

    def rendered(date: Any, parts: list[str], suffix: Any = None) -> list[str]:
        return [str(text) for text in self.parts(date, parts, context, suffix, item)]

    from_, to = rendered(begin, run), rendered(end, run, year_suffix)
    # The affixes of the parts that meet belong around the range.
    child = {child.get("name"): child for child in self.iterchildren()}
    closing = from_[-1].removesuffix(child[run[-1]].get("suffix", "")).rstrip()
    opening = to[0].removeprefix(child[run[0]].get("prefix", ""))
    if run == ["year"]:
        for era, both in (("bc", end.year < 0), ("ad", begin.year > 0 and end.year < 1000)):
            if both:
                closing = closing.removesuffix(str(context.get_single_term(name=era)))

    style = context if self.is_locale_date() else self
    return style.join(
        [
            *rendered(begin, names[:first], year_suffix),
            *from_[:-1],
            f"{closing}\N{EN DASH}{opening}",
            *to[1:],
            *rendered(end, names[last:], year_suffix),
        ]
    )
