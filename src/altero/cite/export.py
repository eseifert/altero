"""BibTeX, BibLaTeX and RIS, written from the CSL JSON an item renders as.

Upstream hands the item JSON to a translation server running Zotero's own
JavaScript translators, which altero has no equivalent of. What it does have is
the CSL JSON conversion the citation formats already use, and CSL is a superset
of what these three formats carry -- so the export is a mapping exercise from
there rather than a second reading of the item.

The serialising is left to `bibtexparser` and `rispy`: tag widths and line
folding are exactly the sort of thing that looks simple and is not.
"""

import re
import unicodedata
from collections.abc import Sequence
from functools import cache
from typing import Any

#: CSL type to BibTeX entry type. BibTeX's vocabulary is much smaller than
#: CSL's, so several types collapse onto `misc`, which is what every other
#: exporter does with them too.
_BIBTEX_TYPES = {
    "article-journal": "article",
    "article-magazine": "article",
    "article-newspaper": "article",
    "article": "article",
    "book": "book",
    "chapter": "incollection",
    "entry": "incollection",
    "entry-dictionary": "incollection",
    "entry-encyclopedia": "incollection",
    "paper-conference": "inproceedings",
    "manuscript": "unpublished",
    "report": "techreport",
    "thesis": "phdthesis",
    "webpage": "misc",
    "post": "misc",
    "post-weblog": "misc",
    "speech": "misc",
    "dataset": "misc",
    "software": "misc",
    "patent": "misc",
    "map": "misc",
    "motion_picture": "misc",
    "broadcast": "misc",
    "song": "misc",
    "graphic": "misc",
    "interview": "misc",
    "personal_communication": "misc",
    "legal_case": "misc",
    "legislation": "misc",
    "bill": "misc",
    "treaty": "misc",
    "document": "misc",
}

#: Where BibLaTeX has a type of its own for what BibTeX calls `misc`.
_BIBLATEX_TYPES = {
    "thesis": "thesis",
    "report": "report",
    "webpage": "online",
    "post": "online",
    "post-weblog": "online",
    "dataset": "dataset",
    "software": "software",
    "patent": "patent",
    "motion_picture": "movie",
    "broadcast": "video",
    "song": "audio",
    "manuscript": "unpublished",
}

#: CSL type to RIS reference type.
_RIS_TYPES = {
    "article-journal": "JOUR",
    "article-magazine": "MGZN",
    "article-newspaper": "NEWS",
    "article": "JOUR",
    "book": "BOOK",
    "chapter": "CHAP",
    "entry": "CHAP",
    "entry-dictionary": "DICT",
    "entry-encyclopedia": "ENCYC",
    "paper-conference": "CONF",
    "manuscript": "MANSCPT",
    "report": "RPRT",
    "thesis": "THES",
    "webpage": "ELEC",
    "post": "ELEC",
    "post-weblog": "BLOG",
    "speech": "SOUND",
    "dataset": "DATA",
    "software": "COMP",
    "patent": "PAT",
    "map": "MAP",
    "motion_picture": "MPCT",
    "broadcast": "MPCT",
    "song": "MUSIC",
    "graphic": "ART",
    "interview": "UNPB",
    "personal_communication": "PCOMM",
    "legal_case": "CASE",
    "legislation": "STAT",
    "bill": "BILL",
    "treaty": "STAT",
    "document": "GEN",
}

#: CSL name variables worth carrying, and the BibTeX field each becomes.
_BIBTEX_NAMES = {
    "author": "author",
    "editor": "editor",
    "translator": "translator",
    "container-author": "bookauthor",
}

#: Words a generated citation key skips when reaching for a title word.
_STOPWORDS = frozenset({"a", "an", "the", "on", "of", "in", "and", "or", "for", "to"})

#: What may appear in a citation key. BibTeX itself is stricter than most
#: readers, so this stays conservative.
_KEY_CHARACTERS = re.compile(r"[^A-Za-z0-9]+")


def _ascii(value: str) -> str:
    """Return ``value`` with accents folded away, for use in a citation key."""
    decomposed = unicodedata.normalize("NFKD", value)
    return "".join(character for character in decomposed if not unicodedata.combining(character))


def _year(csl: dict[str, Any]) -> str:
    issued = csl.get("issued") or {}
    parts = issued.get("date-parts") or [[]]
    return str(parts[0][0]) if parts[0] else ""


#: BibTeX's month macros, which BibTeX.js writes rather than a number.
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")


def _date_parts(csl: dict[str, Any], variable: str = "issued") -> list[int]:
    """Return a date's parts, up to the first that is no month or day.

    A stored ``2019-00-00`` means a year alone, which is how Zotero reads it.
    """
    parts = [int(part) for part in ((csl.get(variable) or {}).get("date-parts") or [[]])[0]]
    for index, last in ((1, 12), (2, 31)):
        if len(parts) > index and not 1 <= parts[index] <= last:
            return parts[:index]
    return parts


def _month(csl: dict[str, Any]) -> str:
    parts = _date_parts(csl)
    return _MONTHS[parts[1] - 1] if len(parts) > 1 else ""


def _date(csl: dict[str, Any], variable: str = "issued") -> str:
    """Return a date in ISO 8601, to the day or as much of it as there is."""
    return "-".join(
        f"{part:02d}" if index else f"{part:04d}"
        for index, part in enumerate(_date_parts(csl, variable))
    )


#: The time of day in a stored access date, ``2019-05-23T01:23:45Z``.
_TIME = re.compile(r"[T ](\d\d:\d\d:\d\d)")


def _ris_date(csl: dict[str, Any], variable: str, rest: str = "") -> str:
    """Return a date as RIS writes one, ``YYYY/MM/DD/`` and any other text.

    The slashes stay when a part is missing: a month alone is ``2019/05//``.
    """
    parts = _date_parts(csl, variable)
    if not parts:
        return ""
    year, month, day = [str(part).zfill(2) for part in parts] + [""] * (3 - len(parts))
    return f"{year.zfill(4)}/{month}/{day}/{rest}"


def _name(name: dict[str, str]) -> str:
    """Return one CSL name as ``Family, Given``, and a ``literal`` as it is."""
    if literal := (name.get("literal") or "").strip():
        return literal
    family = (name.get("family") or "").strip()
    given = (name.get("given") or "").strip()
    return f"{family}, {given}" if family and given else family or given


def _names(csl: dict[str, Any], variable: str) -> list[str]:
    """Return one CSL name variable as ``Family, Given`` strings."""
    return [written for name in csl.get(variable) or [] if (written := _name(name))]


#: What an item's own citation key may not hold: what BibTeX.js keeps out of
#: the keys it makes, and white space. BibTeX.js writes an item's own key as it
#: is, and any of these would end the key or the entry, letting the rest be
#: read as fields or entries of its own.
_KEY_UNSAFE = re.compile(r"[\s\"#%'(),={}~\\]+")


#: The identifiers both translators take out of Extra, by the label of their
#: line, and the field each is written in. The label's case must match.
_EXTRA_IDENTIFIERS = {
    "LCCN": "lccn",
    "MR": "mrnumber",
    "Zbl": "zmnumber",
    "PMCID": "pmcid",
    "PMID": "pmid",
    "DOI": "doi",
}

#: The identifiers BibLaTeX.js alone takes out of Extra, each written as an
#: ``eprint`` of this ``eprinttype``.
_EXTRA_EPRINTS = {"arXiv": "arxiv", "JSTOR": "jstor", "HDL": "hdl", "GoogleBooksID": "googlebooks"}


def _extra(csl: dict[str, Any], *, biblatex: bool) -> tuple[str, list[tuple[str, str]], str]:
    """Return what the translators take out of an item's Extra, and the rest.

    Read as BibTeX.js and BibLaTeX.js read Extra: line by line, blank lines
    dropped. The first line labelled ``Citation Key`` in any case gives the
    key, and each line labelled with an identifier gives that identifier;
    neither is written in the note.

    Returns:
        The citation key, the identifiers as ``(label, value)`` pairs in the
        order Extra has them, and the note.
    """
    key, identifiers, kept = "", [], []
    for line in re.split(r"[\r\n]+", str(csl.get("note") or "")):
        label, _, value = line.strip().partition(":")
        label, value = (label.strip(), value.strip()) if len(label) > 1 else ("", "")
        if value and not key and label.lower() == "citation key":
            key = value
        elif value and (label in _EXTRA_IDENTIFIERS or (biblatex and label in _EXTRA_EPRINTS)):
            identifiers.append((label, value))
        elif line:
            kept.append(line)
    return key, identifiers, "\n".join(kept)


def _suffix(index: int) -> str:
    """Return the ``index``-th disambiguating letter: ``a`` … ``z``, then ``aa``.

    Counting in letters rather than in code points. The obvious ``chr(ord("a")
    + index)`` is right for the first twenty-six and writes punctuation, control
    characters and eventually whole other alphabets after that -- and a
    citation key is something a person types.
    """
    letters = ""
    while True:
        index, remainder = divmod(index, 26)
        letters = chr(ord("a") + remainder) + letters
        if index == 0:
            return letters
        index -= 1


def citation_key(csl: dict[str, Any], taken: dict[str, int]) -> str:
    """Return a citation key for an item, unique within one export.

    Built the way people write them by hand -- first author, year, first real
    word of the title -- because a key is something a person types into a
    document. Collisions within the export get a letter, and an item with
    nothing to build from falls back to its own key, which is unique by
    definition.

    Args:
        taken: The keys used so far, each with how many of the suffixes on it
            are known to be taken: a key only ever becomes taken, so the next
            item with the same stem starts there rather than at ``a``, and a
            thousand items by one author in one year cost a thousand tries
            rather than half a million.
    """
    author = (csl.get("author") or csl.get("editor") or [{}])[0]
    surname = _KEY_CHARACTERS.sub(
        "", _ascii(author.get("family") or author.get("literal") or "")
    ).lower()

    words = _KEY_CHARACTERS.sub(" ", _ascii(str(csl.get("title") or ""))).lower().split()
    word = next((entry for entry in words if entry not in _STOPWORDS), "")

    # A key beginning with a digit is legal but trips up enough tools to be
    # worth avoiding, so a year never leads.
    order = (surname, _year(csl), word) if surname else (word, _year(csl))
    stem = "".join(part for part in order if part)
    if not stem:
        stem = str(csl.get("id", "")).rpartition("/")[2] or "item"

    candidate = stem
    index = taken.get(stem, 0)
    while candidate in taken:
        candidate = f"{stem}{_suffix(index)}"
        index += 1
    taken[stem] = index
    taken.setdefault(candidate, 0)
    return candidate


#: What BibTeX.js writes for each character LaTeX would read as markup. A brace
#: is written with an invisible partner, so that one without its own leaves
#: every brace balanced: BibTeX counts braces whatever stands before them, and
#: an unbalanced one ends the field, letting the rest of a title be read as
#: entries of its own. Two that pair up are written as a plain ``\{`` and
#: ``\}``, as BibLaTeX.js writes every brace.
_LATEX = {
    "|": "{\\textbar}",
    "<": "{\\textless}",
    ">": "{\\textgreater}",
    "~": "{\\textasciitilde}",
    "^": "{\\textasciicircum}",
    "\\": "{\\textbackslash}",
    "{": "\\{\\vphantom{\\}}",
    "}": "\\vphantom{\\{}\\}",
}
_LATEX_MAPPED = re.compile(r"[|<>~^\\{}]")
_LATEX_PREFIXED = re.compile(r"([#$%&_])")

#: A brace, or a character ``.`` does not match in JavaScript, which no pair of
#: braces reaches across.
_BRACE_OR_BREAK = re.compile("[{}\n\r\u2028\u2029]")

#: Fields BibTeX.js protects capitals in; BibLaTeX.js protects them in all.
_CASE_PROTECTED = frozenset({"title", "type", "shorttitle", "booktitle", "series"})

#: Fields written as they are, as are the identifiers taken out of Extra.
#: Braces, which no URL or identifier holds unencoded, are encoded, so that a
#: value cannot end its field.
_VERBATIM = frozenset({"url", "doi", "eprint"} | set(_EXTRA_IDENTIFIERS.values()))

#: The rich text a Zotero field may hold, and the TeX each is written as.
_MARKUP = (
    ("i", "\\textit{", "}"),
    ("b", "\\textbf{", "}"),
    ("sup", "$^{\\textrm{", "}}$"),
    ("sub", "$_{\\textrm{", "}}$"),
    ('span\\sstyle="small-caps"', "\\textsc{", "}"),
    ("sc", "\\textsc{", "}"),
)


def _paired_braces(value: str) -> set[int]:
    """Return where the braces of ``value`` stand that have a partner on their line.

    Of more closing braces in a row than are open, the last ones are taken, as
    BibTeX.js's greedy expression takes them. In one pass: a title is anybody's
    to write, and looking for each pair from the start took minutes on a long
    one, with every other request waiting.
    """
    paired: set[int] = set()
    opened: list[int] = []
    closed: list[int] = []

    def settle() -> None:
        count = min(len(opened), len(closed))
        if count:
            paired.update(opened[-count:], closed[-count:])
            del opened[-count:]
        closed.clear()

    for match in _BRACE_OR_BREAK.finditer(value):
        if match.group() == "}":
            closed.append(match.start())
            continue
        settle()
        if match.group() == "{":
            opened.append(match.start())
        else:
            opened.clear()
    settle()
    return paired


def _escape_latex(value: str) -> str:
    """Escape what LaTeX would read as markup, as BibTeX.js does."""
    paired = _paired_braces(value)

    def written(match: re.Match[str]) -> str:
        character = match.group()
        return f"\\{character}" if match.start() in paired else _LATEX[character]

    return _LATEX_PREFIXED.sub(r"\\\1", _LATEX_MAPPED.sub(written, value))


def _character_class(points: list[int]) -> str:
    """A regular-expression class of the code points ``points``, in ascending order."""
    ranges: list[list[int]] = []
    for point in points:
        if ranges and ranges[-1][1] == point - 1:
            ranges[-1][1] = point
        else:
            ranges.append([point, point])
    return "".join(
        re.escape(chr(first)) + ("-" + re.escape(chr(last)) if last > first else "")
        for first, last in ranges
    )


@cache
def _letters() -> tuple[str, str]:
    """Classes of the letters and the capitals JavaScript's ``\\p{L}`` and ``\\p{Lu}`` name.

    Python's ``re`` has no Unicode property classes, and the translators' rules
    for protecting capitals are written in them. Beyond the third plane there
    are no letters.
    """
    letters = [point for point in range(0x40000) if chr(point).isalpha()]
    capitals = [point for point in letters if unicodedata.category(chr(point)) == "Lu"]
    return _character_class(letters), _character_class(capitals)


@cache
def _words(biblatex: bool) -> tuple[re.Pattern[str], re.Pattern[str]]:
    """A run of what each translator reads as a word's characters, and a capital."""
    letter, upper = _letters()
    return re.compile(f"[{letter}]+" if biblatex else f"[{letter}0-9]+"), re.compile(f"[{upper}]")


def _is_boundary(value: str, index: int) -> bool:
    """Whether JavaScript's ``\\b``, which knows ASCII alone, matches at ``index``."""
    before, after = value[index - 1 : index], value[index : index + 1]
    return (before.isascii() and (before.isalnum() or before == "_")) != (
        after.isascii() and (after.isalnum() or after == "_")
    )


def _protect_capitals(value: str, *, biblatex: bool) -> str:
    """Brace the words whose capitals each translator protects.

    BibTeX.js: every word holding a capital, except a first word capitalised
    only at its start. BibLaTeX.js: words with a capital after their first
    letter. A word begins at a ``\\b``, which can stand inside a run of letters
    beside an accented one, and lasts to the end of the run. Each run is read
    once, where the translators' expressions try every place in it.
    """
    runs, capital = _words(biblatex)
    written: list[str] = []
    done = 0
    for run in runs.finditer(value):
        start, end = run.span()
        capitals = [match.start() for match in capital.finditer(value, start, end)]
        if not capitals:
            continue
        # The first place a word may begin, and the first a capital counts at.
        begins = (index for index in range(start, end) if _is_boundary(value, index))
        if biblatex:
            begin = next(begins, end)
            held = capitals[-1] > begin
        elif start == 0:
            begin = 1 if end > 1 and _is_boundary(value, 1) else 0
            held = capitals[-1] >= 1
        else:
            begin = next((index for index in begins if value[index - 1] != "\n"), end)
            held = capitals[-1] >= begin
        if held:
            written += [value[done:begin], "{", value[begin:end], "}"]
            done = end
    return "".join([*written, value[done:]])


def _markup(value: str, *, biblatex: bool) -> str:
    """Write Zotero's rich text, escaped already, as TeX.

    A tag reaches to the next closing one on its line, around at least one
    character. What was found is kept while it lies ahead, so that a value of
    nothing but opening tags is not searched to its end for each of them.
    """
    for tag, opening, closing in _MARKUP:
        start = re.compile(f"\\{{\\\\textless\\}}{tag}\\{{\\\\textgreater\\}}")
        end = f"{{\\textless}}/{tag.partition('\\s')[0]}{{\\textgreater}}"
        written: list[str] = []
        done = position = 0
        closes = breaks = -1
        while found := start.search(value, position):
            inside = found.end()
            first = inside if biblatex else inside + 1
            if closes < first and (closes := value.find(end, first)) < 0:
                break
            if breaks < inside and (breaks := value.find("\n", inside)) < 0:
                breaks = len(value)
            if closes == inside or breaks < closes:
                position = found.start() + 1
                continue
            written += [value[done : found.start()], opening, value[inside:closes], closing]
            done = position = closes + len(end)
        value = "".join([*written, value[done:]])
    return value


def _latex(
    field: str, value: str, *, biblatex: bool, escaped: bool = False, cased: bool = True
) -> str:
    """Write one field's value as BibTeX.js or BibLaTeX.js writes it.

    Args:
        escaped: Whether ``value`` has been escaped already, as names are,
            one at a time.
        cased: Whether to protect capitals where the translator would.
    """
    if field in _VERBATIM:
        return value.replace("{", "%7B").replace("}", "%7D")
    if not escaped:
        value = _escape_latex(value)
    if cased and biblatex:
        if field != "pages":
            value = _protect_capitals(value, biblatex=True)
    elif cased and field in _CASE_PROTECTED:
        value = _protect_capitals(value, biblatex=False)
    return _markup(value, biblatex=biblatex)


def _latex_name(name: dict[str, str]) -> str:
    """Escape one CSL name, keeping an "and" in it from dividing it.

    A ``literal`` -- a name stored as one field, an institution's most often --
    is braced whole, as BibTeX.js writes it, so that BibTeX reads it as one
    family name rather than taking its last word for one.
    """
    written = _escape_latex(_name(name))
    if (name.get("literal") or "").strip():
        return f"{{{written}}}"
    return re.sub(r" (and) ", r" {\1} ", written, flags=re.IGNORECASE)


def _bibtex_entry(
    csl: dict[str, Any], keywords: Sequence[str], taken: dict[str, int], *, biblatex: bool
) -> dict[str, str]:
    csl_type = str(csl.get("type", "document"))
    entry_type = _BIBTEX_TYPES.get(csl_type, "misc")
    if biblatex:
        entry_type = _BIBLATEX_TYPES.get(csl_type, entry_type)

    # An item's own key, from Extra or else from its field, is used as it is,
    # as the translators use it: neither made unique nor counted as taken.
    explicit, identifiers, note = _extra(csl, biblatex=biblatex)
    explicit = _KEY_UNSAFE.sub("", explicit or str(csl.get("citation-key") or ""))
    entry: dict[str, str] = {
        "ENTRYTYPE": entry_type,
        "ID": explicit or citation_key(csl, taken),
    }
    if note:
        entry["note"] = note

    # BibLaTeX.js writes the names of an item with a literal among them as
    # they are, protecting capitals in none of them.
    literal = any(
        (name.get("literal") or "").strip()
        for variable in _BIBTEX_NAMES
        for name in csl.get(variable) or []
    )
    for variable, field in _BIBTEX_NAMES.items():
        if names := [_latex_name(name) for name in csl.get(variable) or [] if _name(name)]:
            entry[field] = _latex(
                field, " and ".join(names), biblatex=biblatex, escaped=True, cased=not literal
            )

    container = str(csl.get("container-title") or "")
    if container:
        # A journal is a journal; anything a chapter or a paper sits inside is
        # a book as far as BibTeX is concerned.
        entry["journal" if entry_type == "article" else "booktitle"] = container

    simple = {
        "title": "title",
        "publisher": "publisher",
        "publisher-place": "address",
        "volume": "volume",
        "issue": "number",
        "number": "number",
        "edition": "edition",
        "collection-title": "series",
        "DOI": "doi",
        "ISBN": "isbn",
        "ISSN": "issn",
        "URL": "url",
        "abstract": "abstract",
        "genre": "type",
        "number-of-pages": "pages",
        "language": "language",
    }
    for variable, field in simple.items():
        if value := csl.get(variable):
            entry.setdefault(field, str(value))

    # The translators write a field again for each identifier, after the
    # item's own DOI. BibTeX reads the first and ignores the rest, warning, so
    # only the first is written.
    for label, value in identifiers:
        if label in _EXTRA_IDENTIFIERS:
            entry.setdefault(_EXTRA_IDENTIFIERS[label], value)
        elif "eprint" not in entry:
            entry["eprinttype"], entry["eprint"] = _EXTRA_EPRINTS[label], value

    if page := csl.get("page"):
        # BibTeX's range is an en dash written as two hyphens.
        entry["pages"] = re.sub(r"\s*-+\s*", "--", str(page))

    # BibTeX.js writes a year and a month macro, BibLaTeX.js one ISO date.
    if biblatex:
        if date := _date(csl):
            entry["date"] = date
    else:
        if year := _year(csl):
            entry["year"] = year
        if month := _month(csl):
            entry["month"] = month
    if accessed := _date(csl, "accessed"):
        entry["urldate"] = accessed
    if keywords:
        entry["keywords"] = ", ".join(keywords)

    names = set(_BIBTEX_NAMES.values()) | {"ENTRYTYPE", "ID"}
    return {
        field: value if field in names else _latex(field, value, biblatex=biblatex)
        for field, value in entry.items()
    }


def bibtex(
    items: Sequence[dict[str, Any]],
    *,
    keywords: Sequence[Sequence[str]] | None = None,
    biblatex: bool = False,
    taken: dict[str, int] | None = None,
) -> str:
    """Return items as a BibTeX or BibLaTeX file.

    Args:
        items: CSL JSON objects, as :func:`altero.cite.csl_item` produces.
        keywords: Tags for each item, in the same order. Tags are not part of
            CSL, so they are carried alongside rather than folded into it.
        biblatex: Use BibLaTeX's larger set of entry types.
        taken: Citation keys already spoken for, added to as more are made; see
            :func:`citation_key`. A file written in several passes -- an export
            longer than one batch -- passes one through all of them, because a
            citation key is unique within a file and not within a call.
    """
    import bibtexparser
    from bibtexparser.model import Entry, Field

    taken = {} if taken is None else taken
    # Written in the order asked for, which is the order the request sorted by,
    # with each entry's fields in name order and every value in braces but the
    # month, a macro that braces would make text.
    entries = []
    for index, csl in enumerate(items):
        fields = _bibtex_entry(
            csl, (keywords or [])[index] if keywords else (), taken, biblatex=biblatex
        )
        entry_type, key = fields.pop("ENTRYTYPE"), fields.pop("ID")
        entries.append(
            Entry(
                entry_type,
                key,
                [
                    Field(name, fields[name] if name == "month" else f"{{{fields[name]}}}")
                    for name in sorted(fields)
                ],
            )
        )

    layout = bibtexparser.BibtexFormat()
    layout.indent = "  "
    # No middleware: the values are written as they are given. One library per
    # entry, as a library refuses two entries with one key, and two items may
    # have been given the same key of their own. Each entry ends in a newline
    # already; the one joining two makes the blank line between them.
    return "\n".join(
        bibtexparser.write_string(
            bibtexparser.Library([entry]), unparse_stack=[], bibtex_format=layout
        )
        for entry in entries
    )


def _ris_entry(csl: dict[str, Any], keywords: Sequence[str], accessed: str) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "type_of_reference": _RIS_TYPES.get(str(csl.get("type", "document")), "GEN"),
    }

    if title := csl.get("title"):
        entry["title"] = str(title)
    for variable, field in (
        ("author", "authors"),
        ("editor", "secondary_authors"),
        ("translator", "tertiary_authors"),
    ):
        if names := _names(csl, variable):
            entry[field] = names

    if container := csl.get("container-title"):
        entry["journal_name"] = str(container)
    if date := _ris_date(csl, "issued", str((csl.get("issued") or {}).get("season") or "")):
        entry["date"] = date
    if year := _year(csl):
        entry["year"] = year
    time = _TIME.search(accessed)
    if date := _ris_date(csl, "accessed", time[1] if time else ""):
        entry["access_date"] = date

    simple = {
        "volume": "volume",
        "issue": "number",
        "publisher": "publisher",
        "publisher-place": "place_published",
        "DOI": "doi",
        "ISBN": "issn",
        "ISSN": "issn",
        "abstract": "abstract",
        "edition": "edition",
        "language": "language",
        "note": "notes_abstract",
    }
    for variable, field in simple.items():
        if value := csl.get(variable):
            entry.setdefault(field, str(value))

    if url := csl.get("URL"):
        # RIS calls the tag UR and rispy calls it `urls`, plural and a list.
        entry["urls"] = [str(url)]

    if page := csl.get("page"):
        first, _, last = str(page).partition("-")
        entry["start_page"] = first.strip()
        if last.strip():
            entry["end_page"] = last.strip()

    if keywords:
        entry["keywords"] = list(keywords)

    return entry


def ris(
    items: Sequence[dict[str, Any]],
    *,
    keywords: Sequence[Sequence[str]] | None = None,
    accessed: Sequence[str] | None = None,
) -> str:
    """Return items as an RIS file.

    Args:
        items: CSL JSON objects.
        keywords: Tags for each item, in the same order.
        accessed: The stored access date of each item, for its time of day,
            which CSL has no place for.
    """
    import rispy
    from rispy.writer import RisWriter

    class _Writer(RisWriter):
        """RIS as RIS.js writes it: without rispy's record numbers, which are
        not part of the format, and with each line ended in CR LF, as the
        format's specification has it."""

        NEWLINE = "\r\n"

        def set_header(self, count: int) -> str:
            return ""

    if not items:
        return ""
    entries = [
        _ris_entry(csl, keywords[index] if keywords else (), accessed[index] if accessed else "")
        for index, csl in enumerate(items)
    ]
    # rispy leaves a blank line between two records; RIS.js leaves one after
    # each, the last as well.
    return str(rispy.dumps(entries, implementation=_Writer)) + _Writer.NEWLINE
