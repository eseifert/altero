"""JSON responses written by esjson.

Starlette's ``JSONResponse`` writes with the standard library: ``dumps`` to a
``str``, then UTF-8. esjson's ``dumpb`` writes the same bytes without the
``str`` in between, which is where the time goes for text outside ASCII: a
page of a thousand items took 21 ms one way and 7 ms the other. Every module
answers with this class, and the application makes it the default for routes
that return plain values.

``dumpb`` writes a lone surrogate as ``surrogatepass`` encodes it, bytes no
UTF-8 reader accepts, where Starlette's ``encode("utf-8")`` refuses it. Such a
body is rendered Starlette's way instead, so that it fails as it always has.
"""

import re
from typing import Any

import esjson
from starlette.responses import JSONResponse as StarletteJSONResponse

#: Starlette's options: compact, unescaped, and no NaN, which is not JSON.
OPTIONS: dict[str, Any] = {
    "ensure_ascii": False,
    "allow_nan": False,
    "indent": None,
    "separators": (",", ":"),
}

#: U+D800 to U+DFFF as ``surrogatepass`` writes them. In UTF-8 the byte ED is
#: always the first of a character, and only a surrogate follows it with A0-BF.
_SURROGATE = re.compile(rb"\xed[\xa0-\xbf]")


class JSONResponse(StarletteJSONResponse):
    """Starlette's ``JSONResponse``, its bytes written by esjson."""

    def render(self, content: Any) -> bytes:
        body = esjson.dumpb(content, **OPTIONS)
        if _SURROGATE.search(body):
            return esjson.dumps(content, **OPTIONS).encode("utf-8")
        return body
