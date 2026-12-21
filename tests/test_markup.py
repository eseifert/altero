"""Reading the text of a note out of its HTML."""

import re
import time

import pytest

from altero.markup import strip_tags


@pytest.mark.parametrize(
    "text",
    [
        "",
        "plain",
        "<p>One</p>",
        "a < b",
        "a < b > c",
        "<>x</>",
        "<<p>>",
        "<p\nid=1>x",
        "1 > 0",
        "<p>x<",
    ],
)
def test_a_tag_is_what_it_was(text: str) -> None:
    assert strip_tags(text, " ") == re.sub(r"<[^>]+>", " ", text)


@pytest.mark.parametrize("text", ["<" * 500_000, "<p>" + "<" * 500_000, "<>" * 250_000])
def test_a_note_of_tags_left_open_is_read_once(text: str) -> None:
    """Anybody who may write a note could stop the server for minutes with one."""
    started = time.process_time()
    strip_tags(text)

    assert time.process_time() - started < 2
