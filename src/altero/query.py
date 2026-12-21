"""The query parameters shared by the listing endpoints.

Parsing lives here rather than in the API layer so the rules are testable
without a request, and so a different HTTP layer only has to hand over strings.
"""

import math
import re
from dataclasses import dataclass, field
from enum import StrEnum

from altero.atom import (
    CONTENT_INCLUDES,
    ITEM_CONTENT_VALUES,
    NAMED_CONTENT_VALUES,
    TAG_CONTENT_VALUES,
    parse_content,
)
from altero.cite.styles import DEFAULT_LOCALE, DEFAULT_STYLE
from altero.errors import InvalidInputError
from altero.pagination import DEFAULT_LIMIT, MAX_LIMIT, UNLIMITED, clamp_limit
from altero.search import SearchExpression, parse_expressions


class Format(StrEnum):
    """Response formats supported for listing endpoints."""

    JSON = "json"
    ATOM = "atom"
    KEYS = "keys"
    VERSIONS = "versions"
    CSLJSON = "csljson"
    BIB = "bib"
    BIBTEX = "bibtex"
    BIBLATEX = "biblatex"
    BOOKMARKS = "bookmarks"
    COINS = "coins"
    CSV = "csv"
    ENDNOTE_XML = "endnote_xml"
    EVERNOTE = "evernote"
    MODS = "mods"
    RDF_BIBLIONTOLOGY = "rdf_bibliontology"
    RDF_DC = "rdf_dc"
    RDF_ZOTERO = "rdf_zotero"
    REFER = "refer"
    REFWORKS_TAGGED = "refworks_tagged"
    RIS = "ris"
    TEI = "tei"
    WIKIPEDIA = "wikipedia"


#: Formats written from an item rather than describing one: a file to hand to
#: another program. The same sixteen `Zotero_Translate::$exportFormats` names,
#: `csljson` aside -- it is listed there as well but is a citation format here.
#: How each is written is :mod:`altero.cite.formats`, which is not imported from
#: here: it reaches the serialiser, which reaches back into the service layer,
#: and this module is imported by both. `tests/test_export_formats.py` holds
#: the two lists together.
EXPORT_FORMATS = frozenset(
    {
        Format.BIBTEX,
        Format.BIBLATEX,
        Format.BOOKMARKS,
        Format.COINS,
        Format.CSV,
        Format.ENDNOTE_XML,
        Format.EVERNOTE,
        Format.MODS,
        Format.RDF_BIBLIONTOLOGY,
        Format.RDF_DC,
        Format.RDF_ZOTERO,
        Format.REFER,
        Format.REFWORKS_TAGGED,
        Format.RIS,
        Format.TEI,
        Format.WIKIPEDIA,
    }
)

#: Formats the item endpoints answer in.
ITEM_FORMATS = frozenset(Format)

#: Formats every other listing endpoint answers in. Collections, searches and
#: tags have no citation form: upstream rejects `format=bib` on them rather than
#: ignoring it, and a client that asked would otherwise get JSON it did not ask
#: for.
OBJECT_FORMATS = frozenset({Format.JSON, Format.ATOM, Format.KEYS, Format.VERSIONS})

#: Formats a request for one object may ask for. `keys` and `versions` describe
#: a set and say nothing useful about a single object.
SINGLE_OBJECT_FORMATS = (
    frozenset({Format.JSON, Format.ATOM, Format.CSLJSON, Format.BIB}) | EXPORT_FORMATS
)

#: Formats that answer with an Atom entry rather than a JSON envelope for a
#: single object. Collections, searches and tags have no citation form, so this
#: is the only non-JSON format they serve one object in.
SINGLE_NAMED_FORMATS = frozenset({Format.JSON, Format.ATOM})

#: Values `include` accepts. `data` is the item itself; the rest are rendered
#: from it. Upstream also accepts `html`, which is Atom's own and is asked for
#: through `content` instead -- see :mod:`altero.atom`.
INCLUDE_VALUES = frozenset({"data", "bib", "citation", "csljson", "none"}) | {
    str(name) for name in EXPORT_FORMATS
}

#: Parameters that describe a page of results and so cannot apply to a
#: bibliography, which is one rendered document.
_PAGING_PARAMS = ("sort", "direction", "start", "limit")


class QuickSearchMode(StrEnum):
    """Interpretation of the ``q`` parameter."""

    TITLE_CREATOR_YEAR = "titleCreatorYear"
    EVERYTHING = "everything"


class TagSearchMode(StrEnum):
    """Interpretation of the ``q`` parameter on tag endpoints."""

    CONTAINS = "contains"
    STARTS_WITH = "startsWith"


class Direction(StrEnum):
    ASCENDING = "asc"
    DESCENDING = "desc"


#: Sort fields accepted by the item endpoints.
ITEM_SORT_FIELDS = frozenset(
    {
        "dateAdded",
        "dateModified",
        "title",
        "creator",
        "itemType",
        "date",
        "publisher",
        "publicationTitle",
        "journalAbbreviation",
        "language",
        "accessDate",
        "libraryCatalog",
        "callNumber",
        "rights",
        "extra",
        "addedBy",
        # Not upstream's. `dataserver#153` asks for a way to sort a group
        # library by who last touched each item and has been open since 2023;
        # altero records that anyway for `meta.lastModifiedByUser`, so the sort
        # costs nothing beyond accepting the name. Recorded as a divergence in
        # `docs/compatibility.md`.
        "editedBy",
        "serverDateModified",
    }
)

#: Sort fields accepted by the collection and saved search endpoints.
NAMED_SORT_FIELDS = frozenset({"dateAdded", "dateModified", "title", "name"})

#: Sort fields accepted by the tag endpoints.
TAG_SORT_FIELDS = frozenset({"title", "numItems"})

#: Sorts that keep objects in the order a request named them, with the
#: parameter naming them. Each is valid only where that parameter is read.
KEY_LIST_SORTS = {
    "itemKeyList": "itemKey",
    "collectionKeyList": "collectionKey",
    "searchKeyList": "searchKey",
}


@dataclass(frozen=True, slots=True)
class ListQuery:
    """A parsed listing request."""

    response_format: Format = Format.JSON
    include: frozenset[str] = frozenset({"data"})
    #: What ``format=atom`` puts in each entry's ``content``, in the order the
    #: entry emits it. Empty for every other format.
    content: tuple[str, ...] = ()
    item_keys: tuple[str, ...] = ()
    #: The same for a collection or a saved search listing. Each object type
    #: names its own parameter and reads only that one, as upstream does.
    collection_keys: tuple[str, ...] = ()
    search_keys: tuple[str, ...] = ()
    item_types: tuple[SearchExpression, ...] = ()
    tags: tuple[SearchExpression, ...] = ()
    q: str | None = None
    #: Interpretation of ``q``. Item endpoints accept the
    #: :class:`QuickSearchMode` values, tag endpoints the :class:`TagSearchMode`
    #: ones, so this is kept as the validated string.
    qmode: str = QuickSearchMode.TITLE_CREATOR_YEAR
    #: Whether a quick search of everything reaches the text of attachments.
    #: Not a parameter: it is off for a reader the files are withheld from.
    full_text: bool = True
    since: int = 0
    sort: str = "dateModified"
    direction: Direction = Direction.DESCENDING
    limit: int = DEFAULT_LIMIT
    start: int = 0
    include_trashed: bool = False
    #: Citation style, locale and link handling, used by the rendered formats.
    style: str = DEFAULT_STYLE
    locale: str = DEFAULT_LOCALE
    linkwrap: bool = False
    #: Raw query parameters, kept so pagination links can reproduce them.
    raw: tuple[tuple[str, str], ...] = field(default=())


#: The page size a request naming explicit object keys is given, whatever it
#: asked for -- `Zotero_API::MAX_OBJECT_KEYS`, assigned as
#: ``$finalParams['limit']`` the moment ``itemKey``, ``collectionKey`` or
#: ``searchKey`` is seen. It is not a cap on how many keys may be named:
#: upstream never counts them, it filters out the malformed ones and pages the
#: rest. The number matters because it is also the client's own batch size
#: (``Zotero.Sync.APIClient.MAX_OBJECTS_PER_REQUEST``), so a client asking for
#: a hundred objects by name is answered with a hundred rather than a page.
MAX_OBJECT_KEYS = 100

#: Entries a single bibliography may hold. It is both the maximum and the
#: default page size for ``format=bib``: a bibliography is one document, so a
#: client asking for one is not paging through anything.
MAX_BIBLIOGRAPHY_ITEMS = 150


def _parse_enum[T: StrEnum](enum: type[T], value: str | None, default: T, name: str) -> T:
    if value is None:
        return default
    try:
        return enum(value)
    except ValueError:
        raise InvalidInputError(f"Invalid '{name}' value '{value}'") from None


#: The highest version anything can carry: versions are ``INTEGER`` columns,
#: 32 bits wide on PostgreSQL. A ``since`` beyond it asks for nothing, which is
#: what upstream answers, rather than for a comparison the database refuses.
MAX_VERSION = 2**31 - 1

#: Further into a listing than any library reaches, and within what both
#: backends take as an ``OFFSET``.
MAX_START = 2**31 - 1

#: The deepest ``start`` a listing accepts. Upstream refuses more since
#: dataserver 56b69d3: every page of a deep offset scans each row before it,
#: and version-based syncing reaches a whole library without paging that far.
MAX_LIST_START = 50000


def clamp_version(value: int) -> int:
    """Return a requested ``since`` as a version the database can compare.

    Every stored version is at least zero, so a value below zero is held at -1,
    which still asks for everything.
    """
    return max(-1, min(value, MAX_VERSION))


#: What PHP's ``is_numeric`` takes for a number: surrounding whitespace, a
#: sign, a fraction and an exponent are all allowed, hexadecimal is not.
_NUMERIC = re.compile(r"[ \t\n\r\v\f]*[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?[ \t\n\r\v\f]*")


def parse_since(value: str | None) -> int:
    """Return a requested ``since`` as a version, ``0`` if none was given.

    Upstream checks it on every request and refuses one that is not a number,
    rather than ignoring it as it does an unreadable ``limit``. It compares
    what is left with the version column, so a fraction asks for the versions
    above it.

    Raises:
        InvalidInputError: if ``value`` is not a number.
    """
    if value is None or value == "":
        return 0
    if _NUMERIC.fullmatch(value) is None:
        raise InvalidInputError("Invalid value for 'since' parameter")
    return clamp_version(math.floor(max(-MAX_VERSION, min(float(value), MAX_VERSION))))


def _parse_int[T: int | None](value: str | None, default: T, name: str) -> int | T:
    """Return ``value`` as an integer, or ``default`` if it is not one.

    Upstream answers 200 for `limit=abc` rather than rejecting it, so an
    unreadable number is ignored instead of failing the request.
    """
    if value is None or value == "":
        return default
    try:
        return int(value)
    except ValueError:
        return default


def _parse_qmode(value: str | None, *, tag_endpoint: bool) -> str:
    """Return the validated ``qmode``.

    The reference implementation compares lowercased, so ``startsWith`` and
    ``startswith`` are both accepted. The canonical spelling is returned.
    """
    modes: tuple[str, ...] = (
        (TagSearchMode.CONTAINS, TagSearchMode.STARTS_WITH)
        if tag_endpoint
        else (QuickSearchMode.TITLE_CREATOR_YEAR, QuickSearchMode.EVERYTHING)
    )
    if value is None or value == "":
        return modes[0]

    for mode in modes:
        if value.lower() == mode.lower():
            return str(mode)
    raise InvalidInputError(f"Invalid 'qmode' value '{value}'")


def default_direction(sort: str) -> Direction:
    """Return the direction used when the client does not name one.

    Any sort field whose name begins with ``date`` counts down, which is the
    rule the reference implementation applies.
    """
    return Direction.DESCENDING if sort.startswith("date") else Direction.ASCENDING


def limit_maximum(response_format: Format) -> int:
    """Return the largest page size allowed for ``response_format``."""
    if response_format in (Format.KEYS, Format.VERSIONS):
        return UNLIMITED
    if response_format is Format.BIB:
        return MAX_BIBLIOGRAPHY_ITEMS
    return MAX_LIMIT


def default_limit(response_format: Format) -> int:
    """Return the page size used when the client asks for none.

    ``keys`` and ``versions`` are unpaginated by default: clients use them to
    discover everything that changed, so truncating them to 25 would silently
    break syncing.
    """
    if response_format in (Format.KEYS, Format.VERSIONS):
        return UNLIMITED
    if response_format is Format.BIB:
        return MAX_BIBLIOGRAPHY_ITEMS
    return DEFAULT_LIMIT


def _includes_for_content(content: tuple[str, ...]) -> frozenset[str]:
    """Return the ``include`` set an Atom ``content`` needs rendered.

    ``data`` is always in it, whatever was asked for: an entry's title, item
    type and creator summary come from the item's own properties, so the
    envelope has to carry them even when the body is a bibliography or nothing
    at all.
    """
    named = {CONTENT_INCLUDES[value] for value in content}
    return frozenset({"data"}) | {value for value in named if value is not None}


def _parse_include(value: str | None, response_format: Format) -> frozenset[str]:
    """Return the validated ``include`` set.

    Only ``format=json`` carries anything to include in, so asking for it
    elsewhere is rejected rather than ignored: a client that asked for a
    citation and received plain data would have no way to tell. Atom asks the
    same question through ``content``.
    """
    if value is None:
        return frozenset({"data"})

    if response_format is not Format.JSON:
        raise InvalidInputError("'include' is valid only for format=json")

    values = frozenset(part for part in value.split(",") if part)
    for part in sorted(values):
        if part not in INCLUDE_VALUES:
            raise InvalidInputError(f"Invalid 'include' value '{part}'")
    if "none" in values and len(values) > 1:
        raise InvalidInputError("include=none is not valid in multi-format responses")
    return values or frozenset({"data"})


def parse_list_query(
    params: list[tuple[str, str]],
    *,
    sort_fields: frozenset[str],
    default_sort: str = "dateModified",
    tag_endpoint: bool = False,
    formats: frozenset[Format] = OBJECT_FORMATS,
    content_values: frozenset[str] | None = None,
    listing: bool = True,
    key_list_sort: str | None = None,
) -> ListQuery:
    """Build a :class:`ListQuery` from a request's query parameters.

    ``params`` is the full list of pairs rather than a mapping, because ``tag``
    may legitimately appear more than once.

    Args:
        sort_fields: Sort fields this endpoint accepts.
        default_sort: Sort applied when the client names none.
        tag_endpoint: Whether ``qmode`` should be read as a tag search mode
            rather than an item quick-search mode.
        formats: Response formats this endpoint can produce.
        content_values: Atom ``content`` values this endpoint can render.
            Defaults to the item set when every format is on offer and to the
            reduced one otherwise.
        listing: Whether the request lists objects rather than naming one.
            Only a listing is held to :data:`MAX_LIST_START`.
        key_list_sort: The :data:`KEY_LIST_SORTS` entry this endpoint
            accepts, if any.

    Raises:
        InvalidInputError: if a listing asks to start beyond
            :data:`MAX_LIST_START`.
    """
    if content_values is None:
        # An endpoint that can render a bibliography is an item endpoint, and
        # only those have every content value to offer.
        content_values = (
            ITEM_CONTENT_VALUES
            if Format.BIB in formats
            else TAG_CONTENT_VALUES
            if tag_endpoint
            else NAMED_CONTENT_VALUES
        )
    single = {name: value for name, value in params}
    repeated = [value for name, value in params if name == "tag"]

    # Asking for Atom's `content` without a format asks for Atom.
    if "content" in single and "format" not in single:
        single["format"] = Format.ATOM

    # `order` and `newer` are API v2's names for `sort` and `since`, still read
    # in v3 as upstream reads them: an `order` that is a direction sets the
    # direction, any other is the sort, taking along a direction that was
    # passed as `sort`; `newer` yields to an explicit `since`.
    if "order" in single:
        order = single.pop("order")
        if order in (Direction.ASCENDING, Direction.DESCENDING):
            single["direction"] = order
        else:
            if single.get("sort") in (Direction.ASCENDING, Direction.DESCENDING):
                single["direction"] = single["sort"]
            single["sort"] = order
    if "newer" in single:
        single.setdefault("since", single.pop("newer"))

    if len([name for name, _ in params if name == "itemType"]) > 1:
        raise InvalidInputError("Cannot specify 'itemType' more than once")

    response_format = _parse_enum(Format, single.get("format"), Format.JSON, "format")
    if response_format not in formats:
        raise InvalidInputError(f"Invalid 'format' value '{response_format}'")

    if response_format is Format.BIB:
        for name in _PAGING_PARAMS:
            if name in single:
                raise InvalidInputError(f"'{name}' is not valid for format=bib")

    # Upstream's default sort depends on the format: a feed lists items by
    # when they were added, everything else by when they last changed.
    if response_format is Format.ATOM and default_sort == "dateModified":
        default_sort = "dateAdded"

    # A direction supplied as `sort` is moved across and the default sort kept,
    # which is what the reference implementation does.
    sort = single.get("sort") or default_sort
    direction_override = single.get("direction")
    if sort in (Direction.ASCENDING, Direction.DESCENDING):
        direction_override = sort
        sort = default_sort
    if sort in KEY_LIST_SORTS:
        # Upstream's wording, which still calls the parameter `order`.
        if sort != key_list_sort:
            raise InvalidInputError(f"order={sort} is not valid for this request")
        if KEY_LIST_SORTS[sort] not in single:
            raise InvalidInputError(f"order={sort} requires the {KEY_LIST_SORTS[sort]} parameter")
    elif sort not in sort_fields:
        raise InvalidInputError(f"Invalid 'sort' value '{sort}'")

    direction = _parse_enum(Direction, direction_override, default_direction(sort), "direction")

    # Leading, trailing and doubled commas are all tolerated, which is
    # `trim($value, ",")` followed by upstream's filter. Nothing counts them:
    # a client that names more objects than a page holds is paged, not refused.
    item_keys = tuple(key for key in (single.get("itemKey") or "").split(",") if key)
    collection_keys = tuple(key for key in (single.get("collectionKey") or "").split(",") if key)
    search_keys = tuple(key for key in (single.get("searchKey") or "").split(",") if key)

    # `content` is Atom's `include`, and is refused elsewhere for the reason
    # `include` is refused outside JSON: a client that asked for a citation and
    # got something else back has no way to notice.
    if response_format is Format.ATOM:
        content = parse_content(single.get("content"), content_values)
        include = _includes_for_content(content)
    else:
        content = ()
        include = _parse_include(single.get("include"), response_format)
        if "content" in single:
            raise InvalidInputError("'content' is valid only for format=atom")

    start = min(max(0, _parse_int(single.get("start"), 0, "start")), MAX_START)
    if listing and start > MAX_LIST_START:
        raise InvalidInputError(
            f"'start' cannot be greater than {MAX_LIST_START}. To retrieve all data in a "
            "library, use version-based syncing: "
            "https://www.zotero.org/support/dev/web_api/v3/syncing"
        )

    limit = clamp_limit(
        _parse_int(single.get("limit"), None, "limit"),
        maximum=limit_maximum(response_format),
        default=default_limit(response_format),
    )
    # Naming objects sets the page size, over whatever was asked for: upstream
    # assigns it inside the parameter's own case, so it is the last word. What
    # a client that named a hundred keys wants is those hundred, not the first
    # page of them -- and it is the sync's download step that does this, so a
    # short answer there is a library that never finishes coming down.
    #
    # The unpaginated formats keep their own rule. `keys` and `versions` answer
    # with everything by design, and holding them to a hundred would turn a
    # complete answer into a truncated one.
    if (item_keys or collection_keys or search_keys) and limit != UNLIMITED:
        limit = MAX_OBJECT_KEYS

    return ListQuery(
        response_format=response_format,
        include=include,
        content=content,
        item_keys=item_keys,
        collection_keys=collection_keys,
        search_keys=search_keys,
        item_types=parse_expressions([single["itemType"]] if "itemType" in single else []),
        tags=parse_expressions(repeated),
        q=single.get("q") or None,
        qmode=_parse_qmode(single.get("qmode"), tag_endpoint=tag_endpoint),
        since=parse_since(single.get("since")),
        sort=sort,
        direction=direction,
        limit=limit,
        start=start,
        include_trashed=single.get("includeTrashed") == "1",
        style=single.get("style") or DEFAULT_STYLE,
        locale=single.get("locale") or DEFAULT_LOCALE,
        linkwrap=single.get("linkwrap") == "1",
        raw=tuple(params),
    )
