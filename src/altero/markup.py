"""Reading the text of a note out of its HTML."""

import re

_TAG = re.compile(r"<[^>]+>")


def strip_tags(text: str, replacement: str = "") -> str:
    """Return ``text`` with each tag replaced.

    No tag ends after the last ``>``, so nothing is looked for there: a note of
    nothing but ``<``, which anybody who may write one can store, was read to
    its end once for each of them, and took minutes.
    """
    end = text.rfind(">") + 1
    return _TAG.sub(replacement, text[:end]) + text[end:]
