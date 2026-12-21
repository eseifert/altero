"""Reading a request's JSON body as upstream reads it.

``request.json()`` raises whatever the parser raised, and an unhandled
``JSONDecodeError`` is a 500 -- for an empty body, a truncated one, or one cut
in the middle of a string. Upstream decodes every body with ``jsonDecode``,
which answers ``400 "JSON Error: ..."`` and refuses nesting past 20 levels.

Three things Python's parser accepts are refused too, because they fail later
and worse: a lone UTF-16 surrogate, which ``JSON.stringify`` writes for a string
cut in the middle of an emoji and which no database can store; nesting deep
enough to exhaust the stack; and ``NaN``, ``Infinity`` and ``-Infinity``, which
are not JSON -- PHP's ``json_decode`` calls them a syntax error -- and which no
response can carry once stored, so that one in a setting failed every later
listing of the settings.

Once read, every string value has its control characters removed, as
upstream's ``jsonDecode`` passes what it decoded to ``cleanStringRecursive``:
C0 controls but tab and line feed -- so carriage return and NUL too -- and DEL.
This is the one place it happens, for every write a client can send. Kept, they
made the Atom feed and ``content=bib`` malformed XML. Property names are left
as sent, as upstream leaves them.

The browser's routes read their bodies by the same rules: they declare them as
models, which FastAPI parses with ``request.json()``, and :class:`JsonRoute`
hands them a request whose ``json()`` is :func:`decode`.

How many values a body holds is bounded as well as its size. Two bytes of
``[]`` become an object of fifty or more, so a body well inside the size limit
took gigabytes and seconds in which nothing else was answered -- and the
browser's routes read theirs before they know who is asking.
"""

import re
from collections.abc import Callable, Coroutine
from typing import Any, NoReturn

import esjson as json
from fastapi import HTTPException
from fastapi.routing import APIRoute
from starlette.requests import Request
from starlette.responses import Response

from altero.errors import InvalidInputError, RequestTooLargeError

#: How deep a body may nest, as upstream's ``json_decode($json, null, 20)``.
MAX_DEPTH = 20

#: How many values an API body may hold. The largest honest one is a batch of
#: 50 items: this leaves each of them ten thousand.
MAX_VALUES = 500_000

#: The same for the browser's bodies, the largest of which names the items of a
#: selection.
MAX_WEB_VALUES = 100_000

#: A string, or the rest of the body where one is not closed. It never gives
#: back what it matched, so it reads a body once whatever is in it.
_STRING = re.compile(rb'"[^"\\]*+(?:\\.[^"\\]*+)*+"?', re.DOTALL)


#: What upstream's ``cleanString`` removes: C0 but tab and line feed, and DEL.
_CONTROL_CHARACTERS = dict.fromkeys([*range(0x09), *range(0x0B, 0x20), 0x7F])


def _check(value: Any, depth: int) -> Any:
    """Return ``value`` with its strings cleaned, or refuse it."""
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
        return value.translate(_CONTROL_CHARACTERS)
    if isinstance(value, list):
        for index, entry in enumerate(value):
            value[index] = _check(entry, depth + 1)
    elif isinstance(value, dict):
        for name, entry in value.items():
            _check(name, depth + 1)
            value[name] = _check(entry, depth + 1)
    return value


def _refuse_constant(name: str) -> NoReturn:
    raise ValueError(f"{name} is not JSON")


def _most_values(body: bytes) -> int:
    """Return a number ``body`` cannot hold more values than.

    Every value but the first follows a comma or an opening bracket.
    """
    return 1 + body.count(b",") + body.count(b"[") + body.count(b"{")


def _refuse_too_many(body: bytes, limit: int) -> None:
    # The text of notes is full of commas, so strings are set aside, but only
    # for a body that might be refused: almost none come near.
    if _most_values(body) > limit and _most_values(_STRING.sub(b"", body)) > limit:
        raise RequestTooLargeError(f"Request body holds more than {limit} JSON values")


def decode(body: bytes, *, max_values: int = MAX_VALUES) -> Any:
    """Return ``body`` decoded, or raise :class:`InvalidInputError`.

    Raises:
        RequestTooLargeError: It holds more than ``max_values`` values.
    """
    _refuse_too_many(body, max_values)
    try:
        value = json.loads(body, parse_constant=_refuse_constant)
    except RecursionError:
        raise InvalidInputError("JSON Error: Maximum stack depth exceeded") from None
    except UnicodeDecodeError:
        raise InvalidInputError("JSON Error: Malformed UTF-8 characters") from None
    except ValueError:
        raise InvalidInputError("JSON Error: Syntax error, malformed JSON") from None
    return _check(value, 1)


async def read_json(request: Request) -> Any:
    """Return the request's body decoded, or raise :class:`InvalidInputError`."""
    return decode(await request.body())


class _JsonRequest(Request):
    async def json(self) -> Any:
        if not hasattr(self, "_json"):
            try:
                self._json = decode(await self.body(), max_values=MAX_WEB_VALUES)
            except InvalidInputError as error:
                # FastAPI answers anything but this with a message of its own.
                raise HTTPException(400, error.message) from None
            except RequestTooLargeError as error:
                raise HTTPException(413, error.message) from None
        return self._json


class JsonRoute(APIRoute):
    """A route whose JSON body is read by :func:`decode`, for ``route_class``."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def handle(request: Request) -> Response:
            return await handler(_JsonRequest(request.scope, request.receive))

        return handle
