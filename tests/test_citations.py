"""CSL JSON, bibliographies and citations."""

import asyncio
import re
import threading
import time
from collections.abc import Sequence
from typing import Any

import citeprocx_styles
import httpx2
import pytest
from citeprocx import Style
from dateparser.languages import Locale
from sqlalchemy.ext.asyncio import AsyncSession

from altero.cite import (
    bibliography,
    bibtex,
    citation,
    csl_date,
    csl_item,
    dates,
    ris,
    style_name,
)
from altero.cite.layout import Layout
from altero.cite.render import entries
from altero.errors import RequestTooLargeError
from altero.models import Item, Library, LibraryType
from altero.services.auth import get_library
from tests.factories import make_api_key, make_item, make_user

KEY = "P9NiFoyLeZu2bZNvvuQPDWsd"
AUTH = {"Zotero-API-Key": KEY}


@pytest.fixture
async def library(session: AsyncSession) -> Library:
    await make_user(session, user_id=1)
    await make_api_key(session, key=KEY, user_id=1)
    library = await get_library(session, LibraryType.USER, 1)
    await session.commit()
    return library


@pytest.fixture
async def article(session: AsyncSession, library: Library) -> Item:
    return await make_item(
        session,
        library,
        key="AAAA2345",
        item_type="journalArticle",
        fields={
            "title": "A study of things",
            "publicationTitle": "Journal of Things",
            "volume": "7",
            "pages": "12-30",
            "date": "2019-04-03",
            "DOI": "10.1000/xyz",
        },
        creators=[("author", "Jane", "Doe")],
    )


class TestCslJson:
    async def test_an_item_maps_onto_csl_variables(
        self, session: AsyncSession, library: Library, article: Item
    ) -> None:
        csl = csl_item(article, library)

        assert csl["id"] == f"{library.id}/AAAA2345"
        assert csl["type"] == "article-journal"
        assert csl["title"] == "A study of things"
        assert csl["container-title"] == "Journal of Things"
        assert csl["page"] == "12-30"
        assert csl["author"] == [{"family": "Doe", "given": "Jane"}]
        assert csl["issued"] == {"date-parts": [[2019, 4, 3]]}

    async def test_a_base_mapped_field_supplies_its_csl_variable(
        self, session: AsyncSession, library: Library
    ) -> None:
        """`container-title` is `publicationTitle`, which a book section calls
        `bookTitle`. Reaching it needs the schema's base-field mapping."""
        section = await make_item(
            session,
            library,
            item_type="bookSection",
            fields={"title": "A chapter", "bookTitle": "The whole book"},
        )

        assert csl_item(section, library)["container-title"] == "The whole book"

    async def test_the_primary_creator_type_becomes_the_author(
        self, session: AsyncSession, library: Library
    ) -> None:
        """An interview's primary creator is the interviewee, and a style asking
        for an author means that person."""
        interview = await make_item(
            session,
            library,
            item_type="interview",
            fields={"title": "A conversation"},
            creators=[("interviewee", "Ada", "Lovelace"), ("interviewer", "Alan", "Turing")],
        )

        csl = csl_item(interview, library)

        assert csl["author"] == [{"family": "Lovelace", "given": "Ada"}]
        assert csl["interviewer"] == [{"family": "Turing", "given": "Alan"}]

    async def test_several_creators_of_one_type_keep_their_order(
        self, session: AsyncSession, library: Library
    ) -> None:
        item = await make_item(
            session,
            library,
            creators=[("author", "First", "Alpha"), ("author", "Second", "Beta")],
        )

        assert csl_item(item, library)["author"] == [
            {"family": "Alpha", "given": "First"},
            {"family": "Beta", "given": "Second"},
        ]

    async def test_an_unknown_item_type_is_a_document(
        self, session: AsyncSession, library: Library
    ) -> None:
        note = await make_item(session, library, item_type="note", fields={"note": "<p>Hi</p>"})

        assert csl_item(note, library)["type"] == "document"

    async def test_enclosing_quotes_are_stripped(
        self, session: AsyncSession, library: Library
    ) -> None:
        """Zotero uses quotes around a value to mean "leave this alone", and
        the quotes are not part of the title."""
        item = await make_item(session, library, fields={"title": '"Nineteen Eighty-Four"'})

        assert csl_item(item, library)["title"] == "Nineteen Eighty-Four"


class TestDates:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("2019-04-03", {"date-parts": [[2019, 4, 3]]}),
            ("2019-04", {"date-parts": [[2019, 4]]}),
            ("2019", {"date-parts": [[2019]]}),
            ("April 3, 2019", {"date-parts": [[2019, 4, 3]]}),
            ("April 2019", {"date-parts": [[2019, 4]]}),
        ],
    )
    def test_only_the_parts_that_are_present_are_emitted(
        self, raw: str, expected: dict[str, object]
    ) -> None:
        assert csl_date(raw) == expected

    def test_a_season_is_kept_beside_the_year(self) -> None:
        assert csl_date("Spring 2019") == {"date-parts": [[2019]], "season": "Spring"}

    def test_a_date_with_no_year_is_passed_through_literally(self) -> None:
        assert csl_date("forthcoming") == {"literal": "forthcoming"}

    @pytest.mark.parametrize("raw", ["n.d.", "in press", "3 May"])
    def test_a_date_with_no_year_never_borrows_one_from_today(self, raw: str) -> None:
        """A general-purpose date parser fills in what is missing from the
        current date, which turns "no date" into this morning."""
        assert csl_date(raw) == {"literal": raw}

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("15. März 2020", [2020, 3, 15]),
            ("3 Απριλίου 2004", [2004, 4, 3]),
            ("2019년 4월 3일", [2019, 4, 3]),
            ("2019. 4월경", [2019, 4]),
            ("2019年四月", [2019, 4]),
            ("ژانویه ۲۰۰۴", [2004, 1]),
            ("13/5/2014", [2014, 5, 13]),
        ],
    )
    def test_a_date_in_another_language_is_read(self, raw: str, expected: list[int]) -> None:
        assert csl_date(raw) == {"date-parts": [expected]}

    @pytest.mark.parametrize(
        ("raw", "asked"),
        [
            ("forthcoming", set()),
            ("April 2019", {"en"}),
            ("Spring 2019", {"en"}),
            ("15. März 2020", {"en", "de"}),
            ("13/14/2019 99", {"en"}),
            ("1/2/3/4/5/6/7/8", {"en"}),
        ],
    )
    def test_only_languages_that_may_read_a_date_are_asked(
        self, raw: str, asked: set[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Each of the 205 takes some 15 ms to prepare, so asking all of them
        made the first such date after a start take over three seconds."""
        languages = set()
        is_applicable = Locale.is_applicable

        def record(locale: Locale, *args: Any, **kwargs: Any) -> bool:
            languages.add(locale.shortname)
            return is_applicable(locale, *args, **kwargs)

        monkeypatch.setattr(Locale, "is_applicable", record)
        dates.date_parts.cache_clear()
        dates.date_parts(raw)
        assert languages == asked

    def test_a_very_long_text_is_not_read_as_a_date(self) -> None:
        """It took ten seconds for 8,000 characters. A year in it still counts."""
        started = time.monotonic()
        assert csl_date("'" * 8000) == {"literal": "'" * 8000}
        dated = csl_date("about 1998, " + "," * 8000)
        assert time.monotonic() - started < 1
        assert dated is not None
        assert dated["date-parts"] == [[1998]]

    def test_an_empty_date_is_not_a_date(self) -> None:
        assert csl_date("") is None

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("2021/2026", {"date-parts": [[2021], [2026]]}),
            ("1995\u20131996", {"date-parts": [[1995], [1996]]}),
            ("1995--96", {"date-parts": [[1995], [1996]]}),
            ("2021-22", {"date-parts": [[2021], [2022]]}),
            ("2021-05/2021-06", {"date-parts": [[2021, 5], [2021, 6]]}),
            ("ca. 1995", {"date-parts": [[1995]], "circa": True}),
            ("2004-06~", {"date-parts": [[2004, 6]], "circa": True}),
            ("-429?", {"date-parts": [[-429]], "circa": True}),
            ("AD 429", {"date-parts": [[429]]}),
            ("1000\u2013900 BCE", {"date-parts": [[-1000], [-900]]}),
            ("100 BCE-50 CE", {"date-parts": [[-100], [50]]}),
            ("0429BC\u2013-0429 AD", {"date-parts": [[-429], [429]]}),
            ("January 10, 200 BCE", {"date-parts": [[-200, 1, 10]]}),
            ("Summer 429 BCE", {"date-parts": [[-429]], "season": "Summer"}),
            ("2024-02-29", {"date-parts": [[2024, 2, 29]]}),
            ('"1637 and 1662"', {"literal": "1637 and 1662"}),
            ("\u201c2021\u201d", {"literal": "2021"}),
        ],
    )
    def test_a_date_is_read_as_zotero_11_cites_it(
        self, raw: str, expected: dict[str, object]
    ) -> None:
        """From the tests of ``parseEDTF`` and ``itemToCSLJSON`` upstream."""
        assert csl_date(raw) == expected

    @pytest.mark.parametrize(
        "raw", ["-500/-750", "500-750 BCE", "1996-1995", "2026/2021", "2023-02-29", "2021-13"]
    )
    def test_a_range_or_date_that_cannot_be_is_cited_as_it_is_written(self, raw: str) -> None:
        assert csl_date(raw) == {"literal": raw}

    async def test_only_a_citation_reads_ranges(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """Zotero's export translators still take one year out of such a date,
        and an access date is a timestamp."""
        fields = {"title": "T", "date": "1995-96", "accessDate": "2019-05-23T01:23:45Z"}
        await make_item(session, library, key="BBBB2345", fields=fields)
        await make_item(
            session, library, key="CCCC2345", fields={"title": "T", "date": '"Spring 1995"'}
        )
        await session.commit()

        async def read(key: str, form: str) -> httpx2.Response:
            return await client.get(f"/users/1/items/{key}?format={form}", headers=AUTH)

        csl = (await read("BBBB2345", "csljson")).json()
        csl = csl["items"][0] if "items" in csl else csl
        assert csl["issued"] == {"date-parts": [[1995], [1996]]}
        assert csl["accessed"] == {"date-parts": [[2019, 5, 23]]}
        for key in ("BBBB2345", "CCCC2345"):
            assert "PY  - 1995\r\n" in (await read(key, "ris")).text
            assert "date = {1995}" in (await read(key, "biblatex")).text


class TestRendering:
    def _csl(self, **overrides: object) -> dict[str, object]:
        item = {
            "id": "1/AAAA2345",
            "type": "article-journal",
            "title": "A study of things",
            "container-title": "Journal of Things",
            "author": [{"family": "Doe", "given": "Jane"}],
            "issued": {"date-parts": [[2019]]},
            "URL": "https://example.org/study",
        }
        item.update(overrides)
        return item

    def test_a_bibliography_is_wrapped_the_way_the_client_expects(self) -> None:
        html = bibliography([self._csl()], style="apa")

        assert '<div class="csl-bib-body"' in html
        assert 'class="csl-entry"' in html
        assert "Doe" in html

    @pytest.mark.parametrize("locale", ["en-US", "de-DE"])
    def test_a_style_for_one_language_is_rendered_in_it(self, locale: str) -> None:
        """As on zotero.org, whether or not the request names a locale."""
        html = bibliography(
            [self._csl(issued={"date-parts": [[2010, 8]]})],
            style="iso690-author-date-fr-no-abstract",
            locale=locale,
        )

        assert "ao\u00fbt 2010" in html

    def test_a_citation_is_wrapped_in_the_span_upstream_uses(self) -> None:
        html = citation(self._csl(), style="apa")

        assert html.startswith("<span>")
        assert html.endswith("</span>")
        assert "Doe" in html

    @pytest.mark.parametrize(
        ("raw", "style", "expected"),
        [
            ("Spring 2019", "apa", "Doe, J. (2019). A"),
            ("Spring 2019", "modern-language-association", "Things, Spring 2019"),
            ("May 2004-June 2004", "modern-language-association", "Things, 2004"),
            ("forthcoming", "apa", "Doe, J. (forthcoming). A"),
            ("ca. 1995", "apa", "Doe, J. (ca. 1995). A"),
            ("1995-96", "apa", "Doe, J. (1995\u20131996). A"),
            ('"Spring 1995, reprinted"', "apa", "Doe, J. (Spring 1995, reprinted). A"),
        ],
    )
    def test_a_date_is_printed_as_zotero_prints_it(
        self, raw: str, style: str, expected: str
    ) -> None:
        """What citeproc-js in Zotero 11 prints for the same item, except for
        the month and year repeated in what it makes of the unreadable range."""
        html = bibliography([self._csl(type="article-magazine", issued=csl_date(raw))], style=style)

        assert expected in re.sub(r"<[^>]+>", "", html)

    @pytest.mark.parametrize(
        ("begin", "end", "style", "expected"),
        [
            ([1995], [1996], "apa", "Doe, J. (1995\u20131996). A"),
            ([-1000], [-900], "apa", "Doe, J. (1000\u2013900 B.C.E.). A"),
            ([-100], [50], "apa", "Doe, J. (100 B.C.E.\u201350 C.E.). A"),
            ([2021, 5], [2021, 6], "apa", "Doe, J. (2021, May\u2013June). A"),
            ([2021, 5, 1], [2021, 5, 4], "apa", "Doe, J. (2021, May 1\u20134). A"),
            ([2021, 5, 1], [2021, 5, 4], "ieee", "Things, May 01\u201304, 2021"),
            ([2004, 5, 30], [2004, 6, 2], "ieee", "Things, May 30\u2013Jun. 02, 2004"),
            ([2021, 12], [2022, 1], "ieee", "Things, Dec. 2021\u2013Jan. 2022"),
            ([2021], [2021, 5], "apa", "Doe, J. (2021, May). A"),
        ],
    )
    def test_a_range_is_printed_as_zotero_prints_it(
        self, begin: list[int], end: list[int], style: str, expected: str
    ) -> None:
        """What citeproc-js in Zotero 11 prints, except that it gives a range
        across the eras one era, and refuses one that is given to the month at
        one end only."""
        issued = {"date-parts": [begin, end]}

        html = bibliography([self._csl(type="article-magazine", issued=issued)], style=style)

        assert expected in re.sub(r"<[^>]+>", "", html)

    def test_two_ranges_of_one_author_are_told_apart_after_the_range(self) -> None:
        items = [
            self._csl(id=f"1/{key}", title=key, issued={"date-parts": [[1995], [1996]]})
            for key in ("AAAA2345", "BBBB2345")
        ]

        html = bibliography(items, style="apa")

        assert "(1995\u20131996a)" in html
        assert "(1995\u20131996b)" in html

    def test_works_of_one_author_and_year_are_told_apart_by_suffix(self) -> None:
        """As citeproc-js, which upstream renders with, does: 2019a and 2019b."""
        first = self._csl(id="1/AAAA2345", title="First")
        second = self._csl(id="1/BBBB2345", title="Second")

        html = bibliography([first, second], style="apa")

        assert "(2019a)" in html
        assert "(2019b)" in html

    def test_disambiguation_does_not_follow_a_style_into_the_next_render(self) -> None:
        """Parsed styles are cached and reused; a suffix one bibliography
        needed must not appear in another that has nothing to tell apart."""
        first = self._csl(id="1/AAAA2345", title="First")
        second = self._csl(id="1/BBBB2345", title="Second")
        bibliography([first, second], style="apa")

        alone = bibliography([first], style="apa")

        assert "(2019)" in alone
        assert "2019a" not in alone

    def test_mla_cites_by_author_alone_unless_the_title_is_needed(self) -> None:
        """MLA adds the title only to tell works apart (`<if disambiguate>`)."""
        assert citation(self._csl(), style="modern-language-association") == "<span>(Doe)</span>"

    def test_a_shared_surname_is_told_apart_by_given_name(self) -> None:
        jane = self._csl(id="1/AAAA2345")
        john = self._csl(id="1/BBBB2345", author=[{"family": "Doe", "given": "John"}])

        html = bibliography([jane, john], style="modern-language-association")

        assert "Doe, Jane" in html
        assert "Doe, John" in html

    @pytest.mark.parametrize(
        "style",
        [
            "chicago-note-bibliography",
            "chicago-note-bibliography-with-ibid",
            "chicago-fullnote-bibliography",
            "chicago-fullnote-bibliography-with-ibid",
        ],
    )
    def test_a_retired_name_of_chicago_keeps_its_edition(self, style: str) -> None:
        """The first is the API's default. The CSL project now uses these names
        for the 18th edition, which shortens a list of eight authors to three.
        zotero.org still renders the 17th."""
        crowd = [{"family": f"Doe{number}", "given": "Jane"} for number in range(1, 9)]

        assert "Doe8" in bibliography([self._csl(author=crowd)], style=style)
        assert "Doe8" not in bibliography([self._csl(author=crowd)], style="chicago-author-date")

    @pytest.mark.parametrize(
        ("name", "expected"),
        [
            ("apa", "apa"),
            ("nlm", "nlm-citation-sequence"),
            ("nature-genetics", "nature"),
        ],
    )
    def test_a_name_leads_to_the_style_that_is_rendered(self, name: str, expected: str) -> None:
        """Also a retired name, and a journal that uses the style of another."""
        assert style_name(name) == expected

    def test_linkwrap_turns_a_bare_url_into_a_link(self) -> None:
        html = bibliography([self._csl()], style="apa", linkwrap=True)

        assert '<a href="https://example.org/study">https://example.org/study</a>' in html

    @pytest.mark.parametrize(
        ("fields", "style", "address"),
        [
            (
                {"URL": "https://en.wikipedia.org/wiki/Tide_(disambiguation)"},
                "apa",
                "https://en.wikipedia.org/wiki/Tide_(disambiguation)",
            ),
            (
                {"type": "article-journal", "URL": "", "DOI": "10.1000/xyz"},
                "american-medical-association",
                "https://doi.org/10.1000/xyz",
            ),
        ],
    )
    def test_linkwrap_links_the_whole_url_and_doi(
        self, fields: dict[str, str], style: str, address: str
    ) -> None:
        """Upstream links what these fields hold, not what looks like a URL in
        the text: a bracket belongs to it, and a DOI needs no address."""
        item = self._csl(**fields)

        for html in (
            bibliography([item], style=style, linkwrap=True),
            citation(item, style="chicago-fullnote-bibliography", linkwrap=True),
        ):
            assert f'<a href="{address}">' in html

    def test_urls_are_left_alone_without_linkwrap(self) -> None:
        assert "<a href=" not in bibliography([self._csl()], style="apa")

    def test_an_empty_bibliography_renders_nothing(self) -> None:
        assert bibliography([], style="apa") == ""

    def test_markup_in_a_field_is_text(self) -> None:
        """A title is text, and the HTML around it is the renderer's own: a
        field must not be able to add an element, let alone a handler."""
        html = bibliography(
            [self._csl(title='<img src=x onerror="alert(1)"> Cats & dogs')], style="apa"
        )

        assert "<img" not in html.lower()
        assert "&#60;img" in html.lower()
        assert "Cats &#38; dogs" in html

    def test_markup_in_a_name_is_text(self) -> None:
        item = self._csl(author=[{"family": "<script>alert(1)</script>", "given": "Jane"}])

        for html in (bibliography([item], style="apa"), citation(item, style="apa")):
            assert "<script" not in html.lower()

    def test_markup_in_a_url_is_text_and_its_link_still_works(self) -> None:
        html = bibliography(
            [self._csl(URL='https://example.org/?a=1&b="><img src=x onerror=alert(1)>')],
            style="apa",
            linkwrap=True,
        )

        assert "<img" not in html.lower()
        address = "https://example.org/?a=1&#38;b=%22%3E%3Cimg%20src=x%20onerror=alert(1)%3E"
        assert f'<a href="{address}">' in html

    def test_rich_text_markup_is_kept(self) -> None:
        """The few tags citeproc-js reads as formatting inside a field --
        italics for a species name, small caps, `nocase` -- stay formatting."""
        html = bibliography(
            [self._csl(title='Life of <i>Homo sapiens</i> in <span class="nocase">NYC</span>')],
            style="apa",
        )

        assert "<i>Homo sapiens</i>" in html
        assert "NYC" in html
        assert "&#60;" not in html

    def test_a_particle_in_a_given_name_is_not_initialled(self) -> None:
        """A Dutch name typed as "Esther van den" + "Berg" keeps its particle
        whole, as citeproc-js does, rather than becoming "van . den ."."""
        html = bibliography(
            [self._csl(author=[{"family": "Berg", "given": "Esther van den"}])], style="apa"
        )

        assert "Berg, E. van den" in html

    @pytest.mark.parametrize(
        ("style", "expected"), [("apa", "1536\u20131538"), ("chicago-author-date", "1536\u201338")]
    )
    def test_an_abbreviated_page_range_follows_the_style(self, style: str, expected: str) -> None:
        """A range already shortened in the data is first read as its full pages."""
        html = bibliography([self._csl(page="1536-538")], style=style)

        assert expected in html

    def test_a_number_stands_in_a_column_beside_its_entry(self) -> None:
        html = bibliography([self._csl()], style="ieee")

        assert re.search(
            r'<div class="csl-left-margin" style="[^"]*width: 1em;">\[1\]</div>'
            r'<div class="csl-right-inline" style="[^"]*">J\. Doe, ',
            html,
        )

    def test_a_title_standing_in_for_an_author_is_printed_once(self) -> None:
        html = bibliography([self._csl(author=[])], style="apa")

        assert html.count("A study of things") == 1

    @pytest.mark.parametrize(
        ("extra", "expected"),
        [
            ("original-date: 1890", "(Original work published 1890)"),
            ("DOI: 10.1000/xyz\nread twice", "https://doi.org/10.1000/xyz"),
        ],
    )
    def test_a_variable_in_extra_is_cited(self, extra: str, expected: str) -> None:
        """Zotero has no field for some variables, so people write them there."""
        html = bibliography([self._csl(note=extra)], style="apa")

        assert expected in html
        assert "read twice" not in html

    def test_a_style_without_a_bibliography_lists_citations(self) -> None:
        items = [self._csl(), self._csl(id="1/BBBB2345", title="Another")]

        html = bibliography(items, style="bluebook-inline")

        assert html.startswith("<ol>\n\t<li>")
        assert html.count("<li>") == 2

    def test_more_text_than_can_be_cited_is_refused(self) -> None:
        """The processor bounds an entry, so an item cannot take the server's
        memory. That is the item's fault rather than the server's."""
        crowd = [{"family": "D" * 255, "given": "J" * 255} for _ in range(3000)]

        for render in (bibliography, entries):
            with pytest.raises(RequestTooLargeError, match="1/AAAA2345"):
                render([self._csl(author=crowd)], style="bibtex")

    def test_more_data_than_can_be_read_is_refused(self) -> None:
        item = self._csl(abstract="x" * (64 << 20))

        for render in (bibliography, entries):
            with pytest.raises(RequestTooLargeError, match="larger than"):
                render([item], style="apa")


class TestLayout:
    """The inline styles api.zotero.org puts on a numbered bibliography."""

    @staticmethod
    def _entry(label: str, text: str, markup: str = "") -> tuple[str, str]:
        """An entry and its label, which stands in the entry as ``markup``."""
        return (
            f'<div class="csl-left-margin">{markup or label}</div>'
            f'<div class="csl-right-inline">{text}</div>',
            label,
        )

    def test_labels_stand_in_a_column_as_wide_as_the_longest(self) -> None:
        layout = Layout(entry_spacing=0, align_labels=True)

        html = layout.wrap([self._entry("[9]", "One"), self._entry("[10]", "Two", "[<b>10</b>]")])

        assert html == (
            '<div class="csl-bib-body" style="line-height: 1.35; ">\n'
            '  <div class="csl-entry" style="clear: left; ">'
            '<div class="csl-left-margin" style="float: left; padding-right: 0.5em; '
            'text-align: right; width: 2em;">[9]</div>'
            '<div class="csl-right-inline" style="margin: 0 .4em 0 2.5em;">One</div></div>\n'
            '  <div class="csl-entry" style="clear: left; ">'
            '<div class="csl-left-margin" style="float: left; padding-right: 0.5em; '
            'text-align: right; width: 2em;">[<b>10</b>]</div>'
            '<div class="csl-right-inline" style="margin: 0 .4em 0 2.5em;">Two</div></div>\n'
            "</div>"
        )

    def test_entries_beside_a_label_are_still_spaced(self) -> None:
        html = Layout(align_labels=True).wrap([self._entry("1.", "One"), self._entry("2.", "Two")])

        assert html.count('style="clear: left; margin-bottom: 1em;"') == 1
        assert html.count('style="clear: left; "') == 1

    def test_a_hanging_indent_applies_to_the_text_beside_a_label(self) -> None:
        html = Layout(hanging_indent=True, align_labels=True).wrap([self._entry("1.", "One")])

        assert 'style="line-height: 1.35; "' in html
        assert "margin: 0 .4em 0 1.5em;padding-left: 2em; text-indent:-2em;" in html

    def test_a_whole_entry_set_as_its_label_gets_no_column(self) -> None:
        """A few published styles do this, and a column as wide as the entry
        would end up out of sight."""
        html = Layout(align_labels=True).wrap([self._entry("Doe, Jane and John Smith", "One")])

        assert "width" not in html
        assert 'style="float: left; padding-right: 0.5em; "' in html

    @pytest.mark.parametrize(
        ("style", "expected"),
        [("ieee", True), ("nature", True), ("apa", False), ("bibtex", False)],
    )
    def test_whether_labels_are_aligned_is_read_from_the_style(
        self, style: str, expected: bool
    ) -> None:
        compiled = Style.parse(citeprocx_styles.read(style_name(style)))

        assert Layout.of(compiled).align_labels is expected


class TestFormats:
    async def test_csljson_wraps_the_items(
        self, client: httpx2.AsyncClient, library: Library, article: Item
    ) -> None:
        response = await client.get("/users/1/items?format=csljson", headers=AUTH)

        assert response.status_code == 200
        assert response.headers["content-type"].startswith(
            "application/vnd.citationstyles.csl+json"
        )
        assert response.json()["items"][0]["title"] == "A study of things"

    async def test_a_single_item_is_wrapped_the_same_way(
        self, client: httpx2.AsyncClient, library: Library, article: Item
    ) -> None:
        """Upstream wraps one item in the same `items` array, with a note in its
        own source saying it would change that in a later API version."""
        response = await client.get("/users/1/items/AAAA2345?format=csljson", headers=AUTH)

        assert response.json()["items"][0]["id"] == f"{library.id}/AAAA2345"

    async def test_bib_renders_html(
        self, client: httpx2.AsyncClient, library: Library, article: Item
    ) -> None:
        response = await client.get("/users/1/items?format=bib&style=apa", headers=AUTH)

        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/html")
        assert '<div class="csl-bib-body"' in response.text
        assert "Doe" in response.text

    async def test_a_bibliography_carries_no_paging_links(
        self, client: httpx2.AsyncClient, library: Library, article: Item
    ) -> None:
        response = await client.get("/users/1/items?format=bib", headers=AUTH)

        assert "Link" not in response.headers
        assert response.headers["Total-Results"] == "1"

    async def test_paging_parameters_are_refused_for_a_bibliography(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        response = await client.get("/users/1/items?format=bib&limit=5", headers=AUTH)

        assert response.status_code == 400
        assert response.text == "'limit' is not valid for format=bib"

    async def test_an_unknown_style_is_reported(
        self, client: httpx2.AsyncClient, library: Library, article: Item
    ) -> None:
        response = await client.get("/users/1/items?format=bib&style=not-a-style", headers=AUTH)

        assert response.status_code == 404
        assert response.text == "Style not found"

    async def test_a_style_that_could_not_be_a_name_is_refused(
        self, client: httpx2.AsyncClient, library: Library, article: Item
    ) -> None:
        """A URL is a valid style upstream, whose citation server fetches it.
        Fetching one from here would make the server a proxy."""
        response = await client.get(
            "/users/1/items?format=bib&style=https://example.org/evil.csl", headers=AUTH
        )

        assert response.status_code == 400
        assert response.text == "Invalid style"

    @pytest.mark.parametrize(
        "locale",
        [
            # An XPath expression, which a processor could take the name into.
            'x" or count(//*[count(//*[count(//*)>0])>0])>0 or "a"="b',
            'x"]|//*|//*[@xml:lang="',
            "../../en-US",
        ],
    )
    async def test_a_locale_that_could_not_be_one_falls_back_to_english(
        self, client: httpx2.AsyncClient, library: Library, article: Item, locale: str
    ) -> None:
        """As an unknown locale does."""
        english = await client.get("/users/1/items?format=bib", headers=AUTH)

        response = await asyncio.wait_for(
            client.get("/users/1/items", params={"format": "bib", "locale": locale}, headers=AUTH),
            timeout=10,
        )

        assert response.status_code == 200
        assert response.text == english.text

    async def test_a_real_locale_is_still_used(
        self, client: httpx2.AsyncClient, library: Library, article: Item
    ) -> None:
        response = await client.get(
            "/users/1/items?format=bib&style=apa&locale=de-DE", headers=AUTH
        )

        assert response.status_code == 200
        assert "Doe" in response.text

    async def test_the_citation_formats_are_only_for_items(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        response = await client.get("/users/1/collections?format=bib", headers=AUTH)

        assert response.status_code == 400
        assert response.text == "Invalid 'format' value 'bib'"

    async def test_keys_is_not_a_format_for_one_object(
        self, client: httpx2.AsyncClient, library: Library, article: Item
    ) -> None:
        response = await client.get("/users/1/items/AAAA2345?format=keys", headers=AUTH)

        assert response.status_code == 400


class TestInclude:
    async def test_data_is_included_by_default(
        self, client: httpx2.AsyncClient, library: Library, article: Item
    ) -> None:
        (body,) = (await client.get("/users/1/items", headers=AUTH)).json()

        assert "data" in body
        assert "csljson" not in body

    async def test_csljson_can_be_included_beside_the_data(
        self, client: httpx2.AsyncClient, library: Library, article: Item
    ) -> None:
        (body,) = (await client.get("/users/1/items?include=data,csljson", headers=AUTH)).json()

        assert body["data"]["title"] == "A study of things"
        assert body["csljson"]["type"] == "article-journal"

    async def test_asking_only_for_a_citation_leaves_the_data_out(
        self, client: httpx2.AsyncClient, library: Library, article: Item
    ) -> None:
        (body,) = (await client.get("/users/1/items?include=citation", headers=AUTH)).json()

        assert "data" not in body
        assert body["citation"].startswith("<span>")

    async def test_bib_is_rendered_per_item(
        self, client: httpx2.AsyncClient, library: Library, article: Item
    ) -> None:
        (body,) = (await client.get("/users/1/items?include=bib", headers=AUTH)).json()

        assert '<div class="csl-bib-body"' in body["bib"]

    @pytest.mark.parametrize("include", ["bib", "citation"])
    async def test_a_page_with_an_item_too_large_to_cite_is_refused(
        self,
        client: httpx2.AsyncClient,
        session: AsyncSession,
        library: Library,
        article: Item,
        include: str,
    ) -> None:
        """There is no place for an error beside a single item, so the answer
        names it instead of leaving its citation out."""
        crowd = [("author", "J" * 255, "D" * 255)] * 3000
        await make_item(session, library, key="BBBB2345", item_type="book", creators=crowd)

        response = await client.get(f"/users/1/items?include={include}&style=bibtex", headers=AUTH)

        assert response.status_code == 413
        assert f"{library.id}/BBBB2345" in response.text

    async def test_include_none_leaves_the_envelope_bare(
        self, client: httpx2.AsyncClient, library: Library, article: Item
    ) -> None:
        (body,) = (await client.get("/users/1/items?include=none", headers=AUTH)).json()

        assert "data" not in body
        assert body["key"] == "AAAA2345"

    async def test_include_none_cannot_be_combined(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        response = await client.get("/users/1/items?include=none,data", headers=AUTH)

        assert response.status_code == 400

    async def test_an_unknown_include_value_is_refused(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        """It used to be ignored, which answered 200 with data the client did
        not ask for."""
        response = await client.get("/users/1/items?include=nonsense", headers=AUTH)

        assert response.status_code == 400
        assert response.text == "Invalid 'include' value 'nonsense'"

    async def test_include_is_only_meaningful_for_json(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        response = await client.get("/users/1/items?format=keys&include=bib", headers=AUTH)

        assert response.status_code == 400
        assert response.text == "'include' is valid only for format=json"

    async def test_a_single_item_honours_include(
        self, client: httpx2.AsyncClient, library: Library, article: Item
    ) -> None:
        body = (await client.get("/users/1/items/AAAA2345?include=csljson", headers=AUTH)).json()

        assert body["csljson"]["title"] == "A study of things"
        assert "data" not in body


class TestExportFormats:
    """BibTeX, BibLaTeX and RIS, written from the same CSL JSON."""

    async def test_bibtex_writes_an_entry_per_item(
        self, client: httpx2.AsyncClient, library: Library, article: Item
    ) -> None:
        response = await client.get("/users/1/items?format=bibtex", headers=AUTH)

        assert response.status_code == 200
        assert response.headers["content-type"].startswith("application/x-bibtex")
        assert "@article{" in response.text
        assert "author = {Doe, Jane}" in response.text
        assert "journal = {Journal of Things}" in response.text
        assert "pages = {12--30}" in response.text

    async def test_a_citation_key_is_one_a_person_would_type(
        self, client: httpx2.AsyncClient, library: Library, article: Item
    ) -> None:
        body = (await client.get("/users/1/items?format=bibtex", headers=AUTH)).text

        assert "@article{doe2019study," in body

    def test_keys_are_made_unique_within_one_export(self) -> None:
        """Two papers by the same author in the same year, with titles starting
        the same way, would otherwise collide and one would be unusable."""
        entry = {
            "id": "1/AAAA2345",
            "type": "article-journal",
            "title": "Study of things",
            "author": [{"family": "Doe", "given": "Jane"}],
            "issued": {"date-parts": [[2019]]},
        }

        written = bibtex([entry, {**entry, "id": "1/BBBB2345"}])

        assert "@article{doe2019study," in written
        assert "@article{doe2019studya," in written

    def test_the_twenty_seventh_collision_is_still_a_key_somebody_can_type(self) -> None:
        """After ``z`` the letters carry, rather than running on into
        punctuation and control characters."""
        entry = {
            "id": "1/AAAA2345",
            "type": "article-journal",
            "title": "Study of things",
            "author": [{"family": "Doe", "given": "Jane"}],
            "issued": {"date-parts": [[2019]]},
        }

        written = bibtex([{**entry, "id": f"1/{number:08d}"} for number in range(30)])

        assert "@article{doe2019studyz," in written
        assert "@article{doe2019studyaa," in written
        assert "@article{doe2019studyac," in written

    def test_many_collisions_get_the_keys_trying_from_a_would_give(self) -> None:
        """Each item with a stem already taken goes on from where the last
        one's suffixes stopped rather than from ``a``, which is quadratic in
        the items one author wrote in one year. The keys must not change: here
        the same stems, among them stems that are another's suffixed key, are
        given the keys trying every suffix from ``a`` gives."""
        import random

        from altero.cite.export import _suffix, citation_key

        def entry(title: str, number: int) -> dict[str, Any]:
            return {
                "id": f"1/{number:08d}",
                "type": "article-journal",
                "title": title,
                "author": [{"family": "Doe", "given": "Jane"}],
                "issued": {"date-parts": [[2019]]},
            }

        titles = random.Random(5).choices(["Study", "Studya", "Studyb", "Studyaa"], k=1500)
        entries = [entry(title, number) for number, title in enumerate(titles)]

        expected, seen = [], set()
        for item in entries:
            stem = candidate = citation_key(item, {})
            index = 0
            while candidate in seen:
                candidate = f"{stem}{_suffix(index)}"
                index += 1
            seen.add(candidate)
            expected.append(candidate)

        class Taken(dict[str, int]):
            lookups = 0

            def __contains__(self, key: object) -> bool:
                Taken.lookups += 1
                return super().__contains__(key)

        taken = Taken()
        assert [citation_key(item, taken) for item in entries] == expected
        assert len(set(expected)) == len(entries)
        # Trying from ``a`` each time takes some 300,000.
        assert Taken.lookups < 3 * len(entries)

    @pytest.mark.parametrize("biblatex", [False, True])
    def test_an_items_own_citation_key_is_used_as_it_is(self, biblatex: bool) -> None:
        """As BibTeX.js and BibLaTeX.js use it: a ``Citation Key:`` line in
        Extra first, left out of the note, then the ``citationKey`` field;
        neither made unique, nor taken from the keys made for others."""
        entry = {
            "id": "1/AAAA2345",
            "type": "book",
            "title": "Whales",
            "issued": {"date-parts": [[2019]]},
        }

        written = bibtex(
            [
                {
                    **entry,
                    "citation-key": "fieldKey",
                    "note": "Foo: bar\ncitation key :  Extra:Key \n\nOther line",
                },
                {**entry, "citation-key": "fieldKey"},
                {**entry, "citation-key": "fieldKey"},
                {**entry, "note": "Citation Key: whales2019"},
                entry,
            ],
            biblatex=biblatex,
        )

        assert [line for line in written.splitlines() if line.startswith("@")] == [
            "@book{Extra:Key,",
            "@book{fieldKey,",
            "@book{fieldKey,",
            "@book{whales2019,",
            "@book{whales2019,",
        ]
        assert "  note = {Foo: bar\nOther line},\n" in written
        assert "Citation Key" not in written

    @pytest.mark.parametrize("biblatex", [False, True])
    def test_identifiers_in_extra_get_fields_of_their_own(self, biblatex: bool) -> None:
        """As BibTeX.js and BibLaTeX.js write them: a line labelled ``DOI``,
        ``PMID``, ``PMCID``, ``LCCN``, ``MR`` or ``Zbl`` -- in that case -- and
        in BibLaTeX one labelled ``arXiv``, ``JSTOR``, ``HDL`` or
        ``GoogleBooksID``, out of the note. The translators write a field once
        more for each, after the item's own DOI, and BibTeX reads only the
        first; that one is written."""
        extra = (
            "DOI: 10.1/extra\nPMID: 123\npmid: 456\nPMCID: PMC9\nLCCN: 2001-1\n"
            "MR: MR123\nZbl: 0001\narXiv: 2101.00001\nJSTOR: 4242\nHDL: 1/2\n"
            "GoogleBooksID: abc\nPMID:\nOther: x\nCitation Key: ck"
        )
        written = bibtex(
            [
                {
                    "id": "1/AAAA2345",
                    "type": "article-journal",
                    "title": "A",
                    "DOI": "10.1/real",
                    "note": extra,
                },
                {"id": "1/BBBB2345", "type": "book", "title": "B", "note": "PMID: {12}, x"},
            ],
            biblatex=biblatex,
        )

        eprints = "  eprint = {2101.00001},\n  eprinttype = {arxiv},\n" if biblatex else ""
        note = (
            "pmid: 456\n{PMID}:\nOther: x"
            if biblatex
            else "pmid: 456\narXiv: 2101.00001\nJSTOR: 4242\nHDL: 1/2\nGoogleBooksID: abc\n"
            "PMID:\nOther: x"
        )
        assert written == (
            "@article{ck,\n"
            "  doi = {10.1/real},\n" + eprints + "  lccn = {2001-1},\n"
            "  mrnumber = {MR123},\n"
            f"  note = {{{note}}},\n"
            "  pmcid = {PMC9},\n"
            "  pmid = {123},\n"
            "  title = {A},\n"
            "  zmnumber = {0001}\n"
            "}\n"
            "\n"
            "@book{b,\n"
            "  pmid = {%7B12%7D, x},\n"
            "  title = {B}\n"
            "}\n"
        )

    def test_an_items_own_citation_key_cannot_end_its_entry(self) -> None:
        """Written as it is, a key holding a comma, a brace or a space would
        end the key or the entry, so those are left out of it."""
        import bibtexparser

        written = bibtex(
            [
                {
                    "id": "1/AAAA2345",
                    "type": "book",
                    "title": "Whales",
                    "citation-key": 'a}, title = {x}}\n@preamble{"\\input{/etc/passwd}"} b',
                }
            ]
        )

        library = bibtexparser.parse_string(written)
        [entry] = library.entries
        assert len(library.blocks) == 1
        assert entry.key == "atitlex@preambleinput/etc/passwdb"
        assert entry.fields_dict["title"].value == "Whales"

    async def test_an_items_own_citation_key_reaches_the_export(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        response = await client.post(
            "/users/1/items",
            headers=AUTH,
            json=[{"itemType": "book", "title": "Whales", "citationKey": "melville1851"}],
        )
        assert response.json()["successful"]

        body = (await client.get("/users/1/items?format=bibtex", headers=AUTH)).text

        assert body.startswith("@book{melville1851,")

    def test_a_key_never_begins_with_a_digit(self) -> None:
        """Legal in BibTeX, and refused by enough tools downstream to matter."""
        written = bibtex(
            [
                {
                    "id": "1/AAAA2345",
                    "type": "webpage",
                    "title": "A page",
                    "issued": {"date-parts": [[2020]]},
                }
            ]
        )

        assert "@misc{page2020," in written

    def test_bibtex_is_written_field_by_field_in_name_order(self) -> None:
        """The exact text, so that a change of BibTeX writer cannot reshape it."""
        article = {
            "id": "1/AAAA2345",
            "type": "article-journal",
            "title": "Of {DNA} and whales",
            "container-title": "Journal of Tests",
            "author": [{"family": "Doe", "given": "Jane"}],
            "issued": {"date-parts": [[2019, 3]]},
            "page": "1-10",
            "abstract": "Line one\nLine two",
            "note": "50% Ümlaut 漢字",
        }
        book = {
            "id": "1/BBBB2345",
            "type": "book",
            "title": "Moby-Dick",
            "author": [{"family": "Melville", "given": "Herman"}],
            "publisher": "Harper & Brothers",
            "issued": {"date-parts": [[1851]]},
        }

        written = bibtex([article, book], keywords=[["whales", "sea"], []])

        assert written == (
            "@article{doe2019dna,\n"
            "  abstract = {Line one\nLine two},\n"
            "  author = {Doe, Jane},\n"
            "  journal = {Journal of Tests},\n"
            "  keywords = {whales, sea},\n"
            "  month = mar,\n"
            "  note = {50\\% Ümlaut 漢字},\n"
            "  pages = {1--10},\n"
            "  title = {Of \\{{DNA}\\} and whales},\n"
            "  year = {2019}\n"
            "}\n"
            "\n"
            "@book{melville1851moby,\n"
            "  author = {Melville, Herman},\n"
            "  publisher = {Harper \\& Brothers},\n"
            "  title = {Moby-{Dick}},\n"
            "  year = {1851}\n"
            "}\n"
        )
        # A file written in batches puts the blank line between them itself.
        taken: dict[str, int] = {}
        batches = (
            bibtex([article], keywords=[["whales", "sea"]], taken=taken)
            + "\n"
            + bibtex([book], taken=taken)
        )
        assert batches == written
        assert bibtex([]) == ""

    def test_bibtex_escapes_what_latex_would_read_as_markup(self) -> None:
        """As BibTeX.js does, rich text and capitals included: the values here
        are what it writes for the same item. Written as they were, ``%`` began
        a comment, ``&`` and ``_`` stopped a LaTeX build, and ``}`` ended the
        field."""
        written = bibtex(
            [
                {
                    "id": "1/AAAA2345",
                    "type": "article-journal",
                    "title": "50% of R&D_costs ~ #1 <i>in vivo</i>, {RNA}-Seq and } a lone brace",
                    "author": [{"family": "O'Brien and Sons", "given": "Ada"}],
                    "container-title": "Notes & <b>Queries</b>",
                    "URL": "https://example.org/a_b%20c",
                }
            ],
            keywords=[["x^2"]],
        )

        assert written == (
            "@article{obrienandsons50,\n"
            "  author = {O'Brien {and} Sons, Ada},\n"
            "  journal = {Notes \\& \\textbf{Queries}},\n"
            "  keywords = {x{\\textasciicircum}2},\n"
            "  title = {50\\% of {R}\\&{D}\\_costs {\\textasciitilde} \\#1 \\textit{in vivo}, "
            "\\{{RNA}\\vphantom{\\{}\\}-{Seq} and \\} a lone brace},\n"
            "  url = {https://example.org/a_b%20c}\n"
            "}\n"
        )

    @pytest.mark.parametrize("biblatex", [False, True])
    @pytest.mark.parametrize("pattern", ["aé", "a", "<i>", "<i><b>", "{", "}", "{}"])
    def test_a_long_title_is_written_in_one_pass(self, pattern: str, biblatex: bool) -> None:
        """A title is anybody's to write, and any reader exports it. Half of
        what a field holds took from ten seconds to minutes, all of it holding
        up every other request; read once, it takes a fraction of one."""
        entry = {"id": "1/AAAA2345", "type": "book", "title": pattern * (30_000 // len(pattern))}

        started = time.process_time()
        bibtex([entry], biblatex=biblatex)

        assert time.process_time() - started < 5

    @pytest.mark.parametrize("biblatex", [False, True])
    def test_small_capitals_are_closed_by_their_own_tag(self, biblatex: bool) -> None:
        entry = {
            "id": "1/AAAA2345",
            "type": "book",
            "title": 'in <span style="small-caps">bce</span> times',
        }

        assert "in \\textsc{bce} times" in bibtex([entry], biblatex=biblatex)

    @pytest.mark.parametrize("biblatex", [False, True])
    def test_a_value_cannot_end_its_field(self, biblatex: bool) -> None:
        """A title is written by whoever can edit the item, and read by
        whoever exports the library it is in."""
        import bibtexparser

        smuggled = '}, @preamble{"\\input{/etc/passwd}"}, x = {'
        written = bibtex(
            [
                {
                    "id": "1/AAAA2345",
                    "type": "book",
                    "title": f"A {{ title {smuggled}",
                    "author": [{"family": smuggled, "given": "{"}],
                    "URL": f"https://example.org/{smuggled}",
                    "DOI": f"10.1/{smuggled}",
                    "note": f"PMID: {smuggled}\narXiv: {smuggled}",
                }
            ],
            biblatex=biblatex,
        )

        library = bibtexparser.parse_string(written)
        [entry] = library.entries
        assert len(library.blocks) == 1
        assert sorted(entry.fields_dict) == (
            ["author", "doi", "eprint", "eprinttype", "pmid", "title", "url"]
            if biblatex
            else ["author", "doi", "note", "pmid", "title", "url"]
        )
        for value in entry.fields_dict.values():
            assert value.value.count("{") == value.value.count("}")

    @pytest.mark.parametrize(
        ("parts", "bibtex_fields", "biblatex_field"),
        [
            ([2019, 3, 2], "  month = mar,\n  title = {Whales},\n  year = {2019}\n", "2019-03-02"),
            ([2019, 11], "  month = nov,\n  title = {Whales},\n  year = {2019}\n", "2019-11"),
            # A stored 2019-00-00 is a year alone.
            ([2019, 0, 0], "  title = {Whales},\n  year = {2019}\n", "2019"),
        ],
    )
    def test_a_date_is_written_as_each_translator_writes_it(
        self, parts: list[int], bibtex_fields: str, biblatex_field: str
    ) -> None:
        """BibTeX.js writes the year and the month's macro, unbraced, which a
        style can print in any language; BibLaTeX.js writes one ISO date."""
        entry = {
            "id": "1/AAAA2345",
            "type": "book",
            "title": "Whales",
            "issued": {"date-parts": [parts]},
        }

        assert bibtex([entry]) == "@book{whales2019,\n" + bibtex_fields + "}\n"
        assert bibtex([entry], biblatex=True) == (
            "@book{whales2019,\n  date = {" + biblatex_field + "},\n  title = {Whales}\n}\n"
        )

    @pytest.mark.parametrize("biblatex", [False, True])
    def test_a_name_stored_as_one_field_is_braced_whole(self, biblatex: bool) -> None:
        """As BibTeX.js and BibLaTeX.js write it, so that BibTeX does not take
        "Ltd." for a family name and the rest for given names. BibLaTeX.js then
        protects no capitals in the item's names."""
        written = bibtex(
            [
                {
                    "id": "1/AAAA2345",
                    "type": "book",
                    "title": "Annual report",
                    "author": [
                        {"literal": "Smith and Sons, Ltd."},
                        {"family": "McDonald", "given": "Ada"},
                    ],
                    "editor": [{"literal": "R&D Group"}],
                }
            ],
            biblatex=biblatex,
        )

        assert "@book{smithandsonsltdannual," in written
        assert "  author = {{Smith and Sons, Ltd.} and McDonald, Ada},\n" in written
        assert "  editor = {{R\\&D Group}},\n" in written

    async def test_a_name_stored_as_one_field_reaches_the_exports_whole(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        response = await client.post(
            "/users/1/items",
            headers=AUTH,
            json=[
                {
                    "itemType": "report",
                    "title": "Annual report",
                    "creators": [{"creatorType": "author", "name": "American Heart Association"}],
                }
            ],
        )
        assert response.json()["successful"]

        bibtex_body = (await client.get("/users/1/items?format=bibtex", headers=AUTH)).text
        ris_body = (await client.get("/users/1/items?format=ris", headers=AUTH)).text
        csl = (await client.get("/users/1/items?format=csljson", headers=AUTH)).json()

        assert "author = {{American Heart Association}}" in bibtex_body
        assert "AU  - American Heart Association" in ris_body
        # What the API serves as CSL JSON stays as upstream has it.
        assert csl["items"][0]["author"] == [{"family": "American Heart Association", "given": ""}]

    async def test_biblatex_uses_its_own_entry_types(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(
            session,
            library,
            item_type="webpage",
            fields={"title": "A page", "url": "https://example.org"},
        )

        bibtex_body = (await client.get("/users/1/items?format=bibtex", headers=AUTH)).text
        biblatex_body = (await client.get("/users/1/items?format=biblatex", headers=AUTH)).text

        assert "@misc{" in bibtex_body
        assert "@online{" in biblatex_body

    async def test_ris_writes_tagged_lines(
        self, client: httpx2.AsyncClient, library: Library, article: Item
    ) -> None:
        response = await client.get("/users/1/items?format=ris", headers=AUTH)

        assert response.status_code == 200
        assert response.headers["content-type"].startswith("application/x-research-info-systems")
        assert "TY  - JOUR" in response.text
        assert "AU  - Doe, Jane" in response.text
        assert "ER  -" in response.text

    def test_ris_is_written_as_ris_js_writes_it(self) -> None:
        """Each line ended in CR LF, as the format's specification has it, and
        a blank line after every record; a line break inside a value stays as
        it is. A file written in batches is the file written at once."""
        from altero.cite.exportitem import ExportItem
        from altero.cite.formats.bibliographic import Ris

        article = {
            "id": "1/AAAA2345",
            "type": "article-journal",
            "title": "Whales",
            "author": [{"family": "Doe", "given": "Jane"}],
            "abstract": "Line one\nLine two",
        }
        book = {"id": "1/BBBB2345", "type": "book", "title": "Moby-Dick"}

        written = ris([article, book], keywords=[["sea"], []])

        assert written == (
            "TY  - JOUR\r\n"
            "TI  - Whales\r\n"
            "AU  - Doe, Jane\r\n"
            "AB  - Line one\nLine two\r\n"
            "KW  - sea\r\n"
            "ER  - \r\n"
            "\r\n"
            "TY  - BOOK\r\n"
            "TI  - Moby-Dick\r\n"
            "ER  - \r\n"
            "\r\n"
        )
        writer = Ris()
        batches = [
            [ExportItem("journalArticle", "AAAA2345", "", {}, tags=(("sea", 0),), cited=article)],
            [ExportItem("book", "BBBB2345", "", {}, cited=book)],
        ]
        assert "".join(writer.write(batch) for batch in batches) == written
        assert ris([]) == ""

    async def test_the_dates_are_written_as_the_translators_write_them(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """The dataserver's export.test.js: `DA`, `Y2` and `urldate`."""
        dates = {
            "BBBB2345": {"date": "January 1, 2014", "accessDate": "2019-05-23T01:23:45Z"},
            "CCCC2345": {"date": "2014-06"},
            "DDDD2345": {"date": "Spring 2014"},
        }
        for key, fields in dates.items():
            await make_item(session, library, key=key, fields={"title": "T"} | fields)
        await session.commit()

        async def export(key: str, form: str) -> str:
            return (await client.get(f"/users/1/items/{key}?format={form}", headers=AUTH)).text

        ris_dates = {
            key: [
                line
                for line in (await export(key, "ris")).split("\r\n")
                if line[:2] in ("DA", "PY", "Y2")
            ]
            for key in dates
        }
        assert ris_dates == {
            "BBBB2345": ["DA  - 2014/01/01/", "PY  - 2014", "Y2  - 2019/05/23/01:23:45"],
            "CCCC2345": ["DA  - 2014/06//", "PY  - 2014"],
            "DDDD2345": ["DA  - 2014///Spring", "PY  - 2014"],
        }
        for form in ("bibtex", "biblatex"):
            assert "urldate = {2019-05-23}" in await export("BBBB2345", form)
            assert "urldate" not in await export("CCCC2345", form)

    async def test_ris_carries_no_record_numbers(
        self, client: httpx2.AsyncClient, library: Library, article: Item
    ) -> None:
        """The library writes `1.` above each record; RIS files do not have it,
        and a reader that is strict about the first line chokes."""
        body = (await client.get("/users/1/items?format=ris", headers=AUTH)).text

        assert body.lstrip().startswith("TY  - ")

    async def test_tags_are_exported_as_keywords(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library, article: Item
    ) -> None:
        """Tags are not part of CSL, so they have to be carried separately --
        and a library exported without them has lost what somebody typed."""
        from tests.factories import tag_item

        await tag_item(session, library, article, "toread")

        bibtex_body = (await client.get("/users/1/items?format=bibtex", headers=AUTH)).text
        ris_body = (await client.get("/users/1/items?format=ris", headers=AUTH)).text

        assert "keywords = {toread}" in bibtex_body
        assert "KW  - toread" in ris_body

    async def test_one_item_can_be_exported_on_its_own(
        self, client: httpx2.AsyncClient, library: Library, article: Item
    ) -> None:
        response = await client.get("/users/1/items/AAAA2345?format=ris", headers=AUTH)

        assert response.status_code == 200
        assert "TY  - JOUR" in response.text

    async def test_an_export_can_be_included_beside_the_data(
        self, client: httpx2.AsyncClient, library: Library, article: Item
    ) -> None:
        (body,) = (await client.get("/users/1/items?include=data,bibtex", headers=AUTH)).json()

        assert body["data"]["title"] == "A study of things"
        assert body["bibtex"].startswith("@article{")

    async def test_what_is_included_comes_in_name_order(
        self, client: httpx2.AsyncClient, library: Library, article: Item
    ) -> None:
        """As upstream sorts it, whatever order it was asked for in. A set's
        order changes from one server process to the next."""
        included = ["ris", "data", "mods", "bibtex", "csljson", "bib", "tei", "citation", "coins"]

        (body,) = (
            await client.get(f"/users/1/items?include={','.join(included)}", headers=AUTH)
        ).json()

        assert list(body)[-len(included) :] == sorted(included)

    async def test_the_export_formats_are_only_for_items(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        response = await client.get("/users/1/collections?format=ris", headers=AUTH)

        assert response.status_code == 400


class TestAPageOfEntries:
    """A page is rendered in one go, and off the event loop."""

    def _csl(self, key: str, **variables: Any) -> dict[str, Any]:
        return {
            "id": f"1/{key}",
            "type": "article-journal",
            "title": "A study of things",
            "author": [{"family": "Doe", "given": "Jane"}],
            "issued": {"date-parts": [[2019]]},
            **variables,
        }

    @pytest.mark.parametrize("style", ["apa", "ieee", "bluebook-inline"])
    def test_an_entry_does_not_depend_on_the_others(self, style: str) -> None:
        """Each stands beside its own item: no 2019a and 2019b, no [2], and
        nothing of the item before it."""
        items = [
            self._csl("AAAA2345", DOI="10.1000/xyz", note="original-date: 1890"),
            self._csl("BBBB2345"),
            self._csl("CCCC2345", author=[{"family": "Doe", "given": "John"}]),
            self._csl("DDDD2345", title=""),
        ]

        together = entries(items, style=style, linkwrap=True)

        assert together == [entries([item], style=style, linkwrap=True)[0] for item in items]

    def test_only_what_was_asked_for_is_returned(self) -> None:
        ((bib, cite),) = entries([self._csl("AAAA2345")], bib=False, style="apa")

        assert bib is None
        assert cite == "<span>(Doe, 2019)</span>"

    async def test_rendering_leaves_the_event_loop_free(
        self, client: httpx2.AsyncClient, article: Item, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from altero.cite import render

        threads: list[threading.Thread] = []
        original = render._references

        def recorded(items: Sequence[dict[str, Any]]) -> str:
            threads.append(threading.current_thread())
            return original(items)

        monkeypatch.setattr(render, "_references", recorded)
        await client.get("/users/1/items/AAAA2345?format=bib", headers=AUTH)
        await client.get("/users/1/items?include=bib", headers=AUTH)

        assert len(threads) == 2
        assert threading.main_thread() not in threads

    @pytest.mark.parametrize("path", ["?format=bib", "?format=csljson"])
    async def test_reading_the_dates_of_one_item_does_too(
        self, client: httpx2.AsyncClient, article: Item, monkeypatch: pytest.MonkeyPatch, path: str
    ) -> None:
        """The first date in a new language takes over a second."""
        from altero.cite import csljson

        threads: list[threading.Thread] = []
        original = csljson.csl_date

        def recorded(raw: str) -> dict[str, Any] | None:
            threads.append(threading.current_thread())
            return original(raw)

        monkeypatch.setattr(csljson, "csl_date", recorded)
        response = await client.get(f"/users/1/items/AAAA2345{path}", headers=AUTH)

        assert response.status_code == 200
        assert threads
        assert threading.main_thread() not in threads
