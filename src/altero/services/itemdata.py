"""Derivation of an item's sort keys and display metadata.

Both the read path and the write path go through here, so a stored sort key and
the summary shown beside it can never disagree.
"""

import re
from collections.abc import Sequence
from datetime import UTC, datetime

from altero.itemschema import get_schema
from altero.markup import strip_tags
from altero.models import ItemCreator

#: Upstream's ``Zotero_Date`` expressions, which read a date the way the
#: desktop client's ``Zotero.Date.strToDate`` does. PHP's ``\b`` is ASCII.
_SLASH_DATE = re.compile(
    r"^(.*?)\b([0-9]{1,4})(?:([\-/.年])([0-9]{1,2}))?(?:([\-/.月])([0-9]{1,4}))?((?:\b|[^0-9]).*?)$",
    re.ASCII,
)
_YEAR = re.compile(
    r"^(.*?)\b((?:circa |around |about |c\.? ?)?[0-9]{1,4}"
    r"(?: ?B\.? ?C\.?(?: ?E\.?)?| ?C\.? ?E\.?| ?A\.? ?D\.?)|[0-9]{3,4})\b(.*?)$",
    re.ASCII | re.IGNORECASE,
)
_MONTHS = tuple(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
)
_MONTH = re.compile(rf"^(.*)\b({'|'.join(_MONTHS)})[^ ]*(?: (.*)$|$)", re.ASCII | re.IGNORECASE)
_DAY = re.compile(r"\b([0-9]{1,2})(?:st|nd|rd|th)?\b(.*)", re.ASCII | re.IGNORECASE)


def title_field_for(item_type: str) -> str | None:
    """Return the field that acts as the title for ``item_type``.

    Most types call it ``title``; a few use their own name, such as ``caseName``,
    which the schema marks as being based on ``title``.
    """
    schema = get_schema()
    if not schema.is_valid_item_type(item_type):
        return None

    fields = schema.get_item_type(item_type).fields
    for field in fields:
        if field.name == "title" or field.base_field == "title":
            return field.name
    return None


def date_field_for(item_type: str) -> str | None:
    """Return the field that acts as the date for ``item_type``."""
    schema = get_schema()
    if not schema.is_valid_item_type(item_type):
        return None

    for field in schema.get_item_type(item_type).fields:
        if field.name == "date" or field.base_field == "date":
            return field.name
    return None


def derive_sort_title(item_type: str, fields: dict[str, str]) -> str:
    """Return the value items of this type are sorted by when sorting on title."""
    if item_type == "note":
        # A note has no title; Zotero shows the start of its content instead.
        note = fields.get("note", "")
        return strip_tags(note).strip()[:500]

    field = title_field_for(item_type)
    return fields.get(field, "") if field else ""


def derive_sort_creator(creators: Sequence[ItemCreator]) -> str:
    """Return the value items are sorted by when sorting on creator."""
    return creators[0].sort_name if creators else ""


def derive_sort_date(item_type: str, fields: dict[str, str]) -> str:
    """Return the value items are sorted by when sorting on date."""
    field = date_field_for(item_type)
    return fields.get(field, "") if field else ""


def creator_summary(creators: Sequence[ItemCreator]) -> str:
    """Return the ``meta.creatorSummary`` shown for an item."""
    names = [creator.sort_name for creator in creators if creator.sort_name]
    if not names:
        return ""
    if len(names) == 1:
        return names[0]
    if len(names) == 2:
        return f"{names[0]} and {names[1]}"
    return f"{names[0]} et al."


def _number(value: str | int) -> int:
    """The number PHP reads out of a date part, 0 when there is none."""
    return int(value) if value else 0


def _date_parts(text: str) -> tuple[int, int, int]:
    """Return the year, month and day ``Zotero_Date::strToMultipart`` stores.

    A port of upstream's parser as far as the parts go, in its ``en-US``
    locale: a date written with slashes is read month first, and a two-digit
    year is placed in the current century or the last one. A part not found
    is 0.
    """
    text = re.sub(r"\s+", " ", text.strip())
    year: str | int = ""
    month: str | int = ""
    day: str | int = ""
    part = text

    match = _SLASH_DATE.match(text)
    groups = [value or "" for value in match.groups()] if match else []
    # Sane separators, and either every part found or nothing else written.
    # PHP's `empty()` also counts the string "0".
    if match and (
        (not groups[4] or groups[2] == groups[4] or (groups[2], groups[4]) == ("年", "月"))
        and (
            all(groups[index] not in ("", "0") for index in (1, 3, 5))
            or (groups[0] in ("", "0") and groups[6] in ("", "0"))
        )
    ):
        if len(groups[1]) in (3, 4) or groups[2] == "年":
            year, month, day = groups[1], groups[3], groups[5]
        else:
            year, month, day = groups[5], groups[1], groups[3]
        if _number(month) > 12:
            month, day = day, month
        if _number(month) <= 12 and _number(day) <= 31:
            if 0 < _number(year) < 100:
                this_year = datetime.now(UTC).year
                century = this_year - this_year % 100
                year = _number(year) + (
                    century if _number(year) <= this_year % 100 else century - 100
                )
            part = groups[0] + groups[6]
        else:
            year = month = day = ""

    if not _number(year) and (found := _YEAR.match(part)):
        year = found.group(2)
        part = found.group(1) + found.group(3)

    if not _number(month) and (found := _MONTH.match(part)):
        month = _MONTHS.index(found.group(2).lower()) + 1
        part = found.group(1) + (found.group(3) or "")

    if not _number(day) and (found := _DAY.search(part)) and int(found.group(1)) <= 31:
        day = int(found.group(1))

    # `strToMultipart` keeps only a plain year: "300 BC" and "circa 1900"
    # have none it can store.
    return (
        _number(year) if re.fullmatch(r"[0-9]{1,4}", str(year)) else 0,
        _number(month) if _number(month) <= 12 else 0,
        _number(day) if _number(day) <= 31 else 0,
    )


def sort_date_sql(raw: str) -> str:
    """Return the date ``sort=date`` orders by first.

    Upstream stores a date as ``Zotero_Date::strToMultipart`` gives it, the
    date it was read as ahead of the text written -- ``2014-05-02 May 2, 2014``
    -- and sorts by that whole value. This is its first part: a part not found
    is zeros, so a date nothing can be read from is ``0000-00-00``, and an item
    with no date at all has none.
    """
    if not raw:
        return ""
    year, month, day = _date_parts(raw)
    return f"{year:04d}-{month:02d}-{day:02d}"


def parsed_date(raw: str) -> str | None:
    """Return the ``meta.parsedDate`` for a raw date value.

    Only the parts actually present are emitted, so a bare year stays a year.
    As upstream, a date is reported only if the year it was read as appears in
    the text written: ``5/2/14`` has none.
    """
    if not raw:
        return None
    year, month, day = _date_parts(raw)
    if not year or f"{year:04d}" not in raw:
        return None
    if not month:
        return f"{year:04d}"
    if not day:
        return f"{year:04d}-{month:02d}"
    return f"{year:04d}-{month:02d}-{day:02d}"
