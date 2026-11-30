"""Reading a request's JSON body as upstream reads it.

``request.json()`` raises whatever the parser raised, and an unhandled
``JSONDecodeError`` is a 500 -- for an empty body, a truncated one, or one cut
in the middle of a string. Upstream decodes every body with ``jsonDecode``,
which answers ``400 "JSON Error: ..."`` and refuses nesting past 20 levels.

Two things a parser accepts are refused too, because they fail later and worse:
a lone UTF-16 surrogate, which ``JSON.stringify`` writes for a string cut in the
middle of an emoji and which no database can store, and nesting deep enough to
exhaust the stack.
"""

import json
from typing import Any

from starlette.requests import Request

from altero.errors import InvalidInputError

#: How deep a body may nest, as upstream's ``json_decode($json, null, 20)``.
MAX_DEPTH = 20


def _check(value: Any, depth: int) -> None:
    if depth > MAX_DEPTH:
        raise InvalidInputError("JSON Error: Maximum stack depth exceeded")
    if isinstance(value, str):
        if not value.isascii():
            try:
                value.encode()
            except UnicodeEncodeError:
                raise InvalidInputError(
                    "JSON Error: Single unpaired UTF-16 surrogate in unicode escape"
                ) from None
    elif isinstance(value, list):
        for entry in value:
            _check(entry, depth + 1)
    elif isinstance(value, dict):
        for name, entry in value.items():
            _check(name, depth + 1)
            _check(entry, depth + 1)


async def read_json(request: Request) -> Any:
    """Return the request's body decoded, or raise :class:`InvalidInputError`."""
    body = await request.body()
    try:
        value = json.loads(body)
    except RecursionError:
        raise InvalidInputError("JSON Error: Maximum stack depth exceeded") from None
    except UnicodeDecodeError:
        raise InvalidInputError("JSON Error: Malformed UTF-8 characters") from None
    except ValueError:
        raise InvalidInputError("JSON Error: Syntax error, malformed JSON") from None
    _check(value, 1)
    return value
