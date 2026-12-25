"""Text that can go into an XML document.

XML has no way to write some characters, not even escaped, and a parser refuses
the whole document for one of them. Any text a client stored can hold one: a
title with U+FFFF in it made a feed or an export unreadable for everybody.
"""

import re
from xml.sax import saxutils

_NOT_XML = re.compile(r"[\u0000-\u0008\u000b\u000c\u000e-\u001f\ud800-\udfff\ufffe\uffff]")


def writable(text: str) -> str:
    """Return ``text`` without the characters XML cannot hold."""
    return _NOT_XML.sub("", text)


def escape(text: str) -> str:
    """Return ``text`` as the content of an element."""
    return saxutils.escape(writable(text))


def quoteattr(text: str) -> str:
    """Return ``text`` as an attribute's value, quotes included."""
    return saxutils.quoteattr(writable(text))
