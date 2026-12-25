"""Turning the free-text dates Zotero stores into CSL date variables.

A Zotero date field holds whatever the person or the translator typed:
``2019-04-03``, ``April 2019``, ``Spring 1998``, ``n.d.``. CSL wants
``date-parts`` with only the components that are actually known, so the job here
is as much about deciding how much of a date is present as about reading it.

The reference implementation calls its own ``Zotero_Date::strToDate``; this uses
:mod:`dateparser`, which reports the granularity it managed to reach and
recognises the same shapes in a good many languages. A date it cannot read at
all becomes a CSL ``literal``, which is what upstream does with a date carrying
no year.

Ranges, approximate dates, years before the common era and quoted dates are
read first, as Zotero 11 reads them for a citation: ``parseEDTF`` and
``itemToCSLJSON`` in https://github.com/zotero/utilities. The dataserver knows
none of them, and neither do Zotero's export translators, which still take one
year out of such a date; those are answered by :func:`plain_csl_date`.
"""

import re
import unicodedata
from calendar import monthrange
from functools import lru_cache
from itertools import chain
from typing import Any

#: A complete or partial ISO date, which is the common case and is answered
#: without waking the general parser.
_ISO = re.compile(r"^\s*(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?\s*$")

#: A date in straight or curly double quotes, which is cited exactly as written.
_QUOTED = re.compile(r"[\"\u201c](.+)[\"\u201d]")

_BCE = r"B\.?\s?C\.?(?:\s?E\.?)?"
_CE = r"C\.?\s?E\.?|A\.?\s?D\.?"
_IS_BCE = re.compile(_BCE, re.IGNORECASE)
#: A year with an era after it, or before it for the common era: ``429 BCE``,
#: ``AD 429``.
_ERA_YEAR = re.compile(rf"(?:({_CE})\s*)?([0-9]{{1,4}})(?:\s*({_BCE}|{_CE}))?", re.IGNORECASE)
_ERA_RANGE = re.compile(
    rf"{_ERA_YEAR.pattern}\s*-\s*([0-9]{{1,4}})(?:\s*({_BCE}|{_CE}))?", re.IGNORECASE
)
#: An era beside a number, anywhere in a text.
_ERA_BESIDE = re.compile(rf"[0-9]\s*(?:{_BCE}|{_CE})|(?:{_CE})\s*[0-9]", re.IGNORECASE)
_ERAS = re.compile(rf"{_BCE}|{_CE}", re.IGNORECASE)
#: A year before the common era within a spelled-out date: ``January 10, 200 BCE``.
_SPELLED_BCE = re.compile(rf"\b([0-9]{{1,4}})\s?(?:{_BCE})(?![^\W\d_])", re.IGNORECASE)

#: What marks a date as approximate when written before it.
_CIRCA = re.compile(r"(?:~|circa |ca\.? ?|c\. ?|about |around )\s*", re.IGNORECASE)
_DASHES = re.compile(r"[-\u2013\u2014\u2212]+")
#: A signed four-digit year and what else a date or a range of two may hold.
_EDTF = re.compile(r"-?[0-9]{4}[-0-9~?%]*(?:/-?[0-9]{4}[-0-9~?%]*)?")
_EDTF_DATE = re.compile(r"(-?[0-9]{4})(?:-([0-9]{2})(?:-([0-9]{2}))?)?([~?%])?")
_EDTF_CHARACTERS = re.compile(r"[-0-9T:+Z~?%/\s.]*", re.IGNORECASE)
_NEGATIVE_YEAR = re.compile(r"(?:^|/)-[0-9]")
_SHORT_NEGATIVE_YEAR = re.compile(r"(^|/)-([0-9]{1,3})(?=[-~?%/]|$)")
_YEAR_RANGE = re.compile(r"([0-9]{4})-([0-9]{2}|[0-9]{4})")

#: Any four-digit year, used as the last resort before giving up on a date.
_YEAR = re.compile(r"\b(\d{4})\b")

_DIGIT = re.compile(r"\d")

#: The longest text handed to :mod:`dateparser`, which takes over a second for
#: a thousand characters of the wrong kind. No date is as long, and a field may
#: hold 65,000.
_LONGEST = 100

#: Settings for :mod:`dateparser`. Two of them matter:
#:
#: Relative parsing is off, because a publication date is never "two days ago"
#: and leaving it on lets stray words resolve against today.
#:
#: A year is required, because without it the parser fills in the missing parts
#: from today: ``n.d.`` -- which is precisely a statement that there is no date
#: -- comes back as this morning. A date with no year belongs in a CSL
#: ``literal`` instead.
_SETTINGS = {
    "PARSERS": ["custom-formats", "absolute-time"],
    "PREFER_DAY_OF_MONTH": "first",
    "RETURN_AS_TIMEZONE_AWARE": False,
    "REQUIRE_PARTS": ["year"],
}

#: The letters of Korean, taken apart by normalization, and of Japanese and Chinese.
_CJK = r"\u1100-\u11ff\u3040-\u30ff\u3400-\u9fff"

#: A word in a date. Each of the letters above counts as one, because spaces do
#: not separate words there: ``2019年四月``.
_WORD = re.compile(rf"[{_CJK}]|[^\W\d_{_CJK}]+")

#: Arabic and Persian are often typed with each other's yeh and kaf, and
#: :mod:`dateparser` reads either.
_SAME_LETTERS = str.maketrans("\u06cc\u06a9", "\u064a\u0643")


def _words(text: str) -> set[str]:
    """Return the words of a text, without case and accents."""
    letters = (c for c in unicodedata.normalize("NFKD", text) if unicodedata.category(c) != "Mn")
    return set(_WORD.findall("".join(letters).lower().translate(_SAME_LETTERS)))


@lru_cache(maxsize=1)
def _vocabulary() -> dict[str, set[str]]:
    """Return the languages that know each word :mod:`dateparser` finds in dates."""
    from dateparser.languages.loader import LocaleDataLoader

    vocabulary: dict[str, set[str]] = {}
    # A loader of its own, which takes its copy of the data with it.
    for language in LocaleDataLoader().get_locales():
        known = [entry for entry in language.info.values() if isinstance(entry, list)]
        known += language.info.get("relative-type", {}).values()
        for text in chain.from_iterable(known):
            if isinstance(text, str):
                for word in _words(text):
                    vocabulary.setdefault(word, set()).add(language.shortname)
    return vocabulary


@lru_cache(maxsize=256)
def _parser(languages: tuple[str, ...]) -> Any:
    """Return the shared parser for some languages, built on first use.

    Importing :mod:`dateparser` takes a while, so a server that never renders a
    citation never does.
    """
    from dateparser.date import DateDataParser

    return DateDataParser(languages=list(languages), settings=_SETTINGS)


def _read(value: str) -> Any:
    """Return what :mod:`dateparser` reads in a text, asking few of its languages.

    Left to itself, it tries all 205 on a text that none can read, such as
    ``Spring 2019``, and prepares each of them on first use, which takes seconds.
    English goes first there as well. After it, only a language that knows a
    word of the text is asked. Number words do not count, so ``UN 2004`` is not
    January 2004 in French. A text of nothing but numbers, in whichever digits,
    is read in English or not at all: no other language knows more about it.
    """
    parsed = _parser(("en",)).get_date_data(value)
    words = _words(value)
    if parsed["date_obj"] is not None or not words:
        return parsed
    vocabulary = _vocabulary()
    languages = set().union(*(vocabulary.get(word, ()) for word in words)) - {"en"}
    return _parser(tuple(sorted(languages))).get_date_data(value) if languages else parsed


@lru_cache(maxsize=4096)
def date_parts(raw: str) -> tuple[int, ...] | None:
    """Return the year, month and day known for ``raw``, as far as they go.

    Returns:
        A tuple of one to three integers, or ``None`` when no date could be
        read. Months are 1-indexed, as CSL expects them. A part that is no
        month or day, as in ``2019-00-00`` or ``1995-96``, ends the date
        before it.
    """
    value = (raw or "").strip()
    if not value:
        return None

    if match := _ISO.match(value):
        known = [int(match[1])]
        for part, last in ((match[2], 12), (match[3], 31)):
            if not part or not 1 <= int(part) <= last:
                break
            known.append(int(part))
        return tuple(known)

    # Without a digit there is no year, and nothing is read without one.
    if len(value) > _LONGEST or not _DIGIT.search(value):
        return None
    try:
        parsed = _read(value)
    except ValueError, TypeError, RecursionError, OverflowError:
        # dateparser raises on some malformed input rather than reporting it as
        # unparseable, and a bad date in one field must not fail the request.
        return None

    date = parsed["date_obj"]
    if date is None:
        return None

    period = parsed["period"]
    if period == "year":
        return (date.year,)
    if period == "month":
        return (date.year, date.month)
    return (date.year, date.month, date.day)


def iso_date(raw: str) -> str:
    """Return a stored date as far as it is known, in ISO order.

    ``Zotero.Date.strToISO``, which the OpenURL context object and several
    export formats write dates with: a year alone stays a year, and a date that
    cannot be read at all is empty rather than guessed at.
    """
    parts = date_parts(raw)
    if not parts:
        return ""
    return "-".join(f"{part:02d}" if index else f"{part:04d}" for index, part in enumerate(parts))


def plain_csl_date(raw: str) -> dict[str, Any] | None:
    """Return the CSL date variable for a date read as a single one.

    A date with no readable year is passed through as a ``literal`` rather than
    dropped, so ``forthcoming`` still reaches the citation processor. A year
    with unparseable text beside it -- ``Spring 2019`` -- keeps that text as the
    CSL ``season``, which is where upstream puts it too.
    """
    value = (raw or "").strip()
    if not value:
        return None

    if parts := date_parts(value):
        return {"date-parts": [list(parts)]}

    if match := _YEAR.search(value):
        date: dict[str, Any] = {"date-parts": [[int(match.group(1))]]}
        remainder = (value[: match.start()] + " " + value[match.end() :]).strip(" ,.-/")
        # Only words are worth keeping: the leftovers of a range or a stray
        # separator say nothing a style could render.
        if re.search(r"[^\W\d_]", remainder):
            date["season"] = remainder
        return date

    return {"literal": value}


def csl_date(raw: str) -> dict[str, Any] | None:
    """Return the CSL date variable a citation is made with.

    As Zotero 11: ``1995-96`` is a range, ``ca. 1995`` approximate, ``429 BCE``
    the year -429, and a date in quotation marks is cited as it is written. One
    written like these that cannot be read, such as a range that runs
    backwards, is passed through as it is, because reading a single year out of
    it would cite the wrong one.
    """
    value = (raw or "").strip()
    if match := _QUOTED.fullmatch(value):
        return {"literal": match[1]}
    # Nothing below is as long, and some patterns would take their time.
    if len(value) > _LONGEST:
        return plain_csl_date(value)
    if date := _edtf_date(value):
        return date
    if _looks_like_edtf(value):
        return {"literal": value}
    if match := _SPELLED_BCE.search(value):
        # Read the rest with a year the parser takes, then put the real one in.
        rest = f"{value[: match.start()]} 2000 {value[match.end() :]}"
        date = plain_csl_date(" ".join(rest.split())) or {}
        if "date-parts" in date:
            date["date-parts"][0][0] = -int(match[1])
            return date
    return plain_csl_date(value)


def _plain_dashes(value: str) -> str:
    return _DASHES.sub("-", value)


def _without_circa(value: str) -> str:
    return _CIRCA.sub("", value, count=1) if _CIRCA.match(value) else value


def _era_to_edtf(value: str) -> str | None:
    """Return a year or a range of years with an era as signed years.

    An era on one year of a range holds for both, so ``1000-900 BCE`` is
    ``-1000/-0900``.
    """
    match = _ERA_RANGE.fullmatch(value) or _ERA_YEAR.fullmatch(value)
    if not match:
        return None
    before, begin, after, *rest = match.groups()
    end, end_era = rest or (None, None)
    era = before or after or end_era
    if (before and after) or not era:
        return None
    # Neither era has a year zero.
    if not int(begin) or (end and not int(end)):
        return None

    def signed(year: str, marker: str) -> str:
        return ("-" if _IS_BCE.fullmatch(marker) else "") + year.zfill(4)

    edtf = signed(begin, era)
    return f"{edtf}/{signed(end, end_era or era)}" if end else edtf


def _looks_like_edtf(value: str) -> bool:
    """Whether a date is written in one of the ways :func:`_edtf_date` reads.

    An era counts only beside digits and punctuation. A spelled-out date such
    as ``January 10, 200 BCE`` has a month and day to keep.
    """
    value = _without_circa(_plain_dashes(value))
    if _NEGATIVE_YEAR.search(value) or _EDTF.fullmatch(value):
        return True
    return bool(_ERA_BESIDE.search(value) and _EDTF_CHARACTERS.fullmatch(_ERAS.sub("", value)))


def _edtf_date(value: str) -> dict[str, Any] | None:
    """Return the CSL date for the part of EDTF Zotero reads, and its shorthands.

    EDTF is ISO 8601-2: ``2021/2026``, ``2004-06~``, ``-0429``. Its seasons
    are not read, because ``2021-22`` is far more often a range of years.
    """
    value = _plain_dashes(value)
    circa = bool(_CIRCA.match(value))
    value = _without_circa(value)
    value = _era_to_edtf(value) or value
    value = _SHORT_NEGATIVE_YEAR.sub(lambda m: f"{m[1]}-{m[2].zfill(4)}", value)

    if match := _YEAR_RANGE.fullmatch(value):
        begin, end = int(match[1]), int(match[2])
        if len(match[2]) == 2:
            # Up to 12 it is a month; above, the end of `1995-96`.
            end = begin // 100 * 100 + end if end > 12 else 0
        if end > begin:
            value = f"{match[1]}/{end:04d}"

    if not _EDTF.fullmatch(value):
        return None

    dates = []
    for text in value.split("/"):
        match = _EDTF_DATE.fullmatch(text)
        if not match:
            return None
        parts = [int(part) for part in match.groups()[:3] if part]
        if len(parts) > 1 and not 1 <= parts[1] <= 12:
            return None
        # `monthrange` gives the length of a month in the Gregorian calendar,
        # which repeats every 400 years, for years a `datetime` cannot hold.
        if len(parts) > 2 and not 1 <= parts[2] <= monthrange(parts[0] % 400 + 2000, parts[1])[1]:
            return None
        circa = circa or bool(match[4])
        dates.append(parts)

    # A range has to run forwards.
    if len(dates) == 2 and _comparable(dates[1]) <= _comparable(dates[0]):
        return None
    return {"date-parts": dates} | ({"circa": True} if circa else {})


def _comparable(parts: list[int]) -> int:
    year, month, day = [*parts, 0, 0][:3]
    return year * 10000 + month * 100 + day
