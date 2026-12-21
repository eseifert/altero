"""A request body that is not JSON a database can take is a 400.

``request.json()`` raised whatever the parser raised, and that reached the
client as a 500: an empty body, one cut short, nesting deep enough to exhaust
the stack, or a lone UTF-16 surrogate, which ``JSON.stringify`` writes for a
string cut in the middle of an emoji. Upstream's ``jsonDecode`` answers all of
them with ``400 "JSON Error: ..."``.
"""

import importlib
import pkgutil
from xml.etree import ElementTree

import httpx2
import pytest
from fastapi import params
from fastapi.routing import APIRoute
from sqlalchemy.ext.asyncio import AsyncSession

from altero.api import jsonbody, routes
from altero.api.jsonbody import MAX_DEPTH, JsonRoute, decode
from altero.errors import InvalidInputError, RequestTooLargeError
from altero.models import Library, LibraryType
from altero.services.auth import get_library
from tests.factories import make_api_key, make_item, make_user
from tests.test_web_routes import csrf_headers, register

KEY = "P9NiFoyLeZu2bZNvvuQPDWsd"
JSON = {"Zotero-API-Key": KEY, "Content-Type": "application/json"}


@pytest.fixture
async def library(session: AsyncSession) -> Library:
    await make_user(session, user_id=1)
    await make_api_key(session, key=KEY, user_id=1)
    library = await get_library(session, LibraryType.USER, 1)
    await session.commit()
    return library


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (b"", "Syntax error, malformed JSON"),
        (b'[{"itemType":', "Syntax error, malformed JSON"),
        (b"[" * 200_000, "Maximum stack depth exceeded"),
        (b'[{"itemType": "book", "title": "\\ud83d"}]', "Single unpaired UTF-16 surrogate"),
        (b'["\xc3"]', "Malformed UTF-8 characters"),
    ],
)
@pytest.mark.parametrize("path", ["/users/1/items", "/users/1/collections", "/users/1/settings"])
async def test_a_body_that_cannot_be_read_is_a_400(
    client: httpx2.AsyncClient, library: Library, path: str, body: bytes, message: str
) -> None:
    response = await client.post(path, headers=JSON, content=body)

    assert response.status_code == 400
    assert response.text.startswith("JSON Error: ")
    assert message in response.text


async def test_nesting_is_held_to_upstream_s_depth(
    client: httpx2.AsyncClient, library: Library
) -> None:
    deep = "[" * MAX_DEPTH + "]" * MAX_DEPTH
    deeper = "[" * (MAX_DEPTH + 1) + "]" * (MAX_DEPTH + 1)

    within = await client.post("/users/1/items", headers=JSON, content=deep)
    beyond = await client.post("/users/1/items", headers=JSON, content=deeper)

    assert "JSON Error" not in within.text
    assert beyond.text == "JSON Error: Maximum stack depth exceeded"


async def test_a_whole_emoji_is_stored(client: httpx2.AsyncClient, library: Library) -> None:
    response = await client.post(
        "/users/1/items", headers=JSON, content=b'[{"itemType": "book", "title": "\\ud83d\\udcda"}]'
    )

    assert response.json()["successful"]["0"]["data"]["title"] == "\N{BOOKS}"


@pytest.mark.parametrize("constant", ["NaN", "Infinity", "-Infinity"])
async def test_a_number_json_has_no_spelling_for_is_refused(
    client: httpx2.AsyncClient, library: Library, constant: str
) -> None:
    """Python's parser reads them; PHP's ``json_decode`` calls them a syntax error.

    Read, they were stored, and a setting holding one failed every later
    listing of the settings with a 500, since no JSON response can carry it.
    """
    setting = f'{{"tagColors": {{"value": [{{"name": "a", "color": {constant}}}]}}}}'
    item = f'[{{"itemType": "book", "title": {constant}}}]'

    refused = [
        await client.post("/users/1/settings", headers=JSON, content=setting),
        await client.post("/users/1/items", headers=JSON, content=item),
    ]

    for response in refused:
        assert response.status_code == 400
        assert response.text == "JSON Error: Syntax error, malformed JSON"
    listing = await client.get("/users/1/settings", headers=JSON)
    assert listing.status_code == 200
    assert listing.json() == {}


async def test_full_text_counts_must_be_numbers_json_can_spell(
    client: httpx2.AsyncClient, session: AsyncSession, library: Library
) -> None:
    await make_item(session, library, key="AAAA2345", item_type="attachment")

    response = await client.put(
        "/users/1/items/AAAA2345/fulltext",
        headers=JSON,
        content=b'{"content": "text", "indexedChars": Infinity, "totalChars": 4}',
    )

    assert response.status_code == 400
    assert response.text == "JSON Error: Syntax error, malformed JSON"


async def test_the_browser_reads_its_bodies_by_the_same_rules(client: httpx2.AsyncClient) -> None:
    assert (await register(client)).status_code == 201
    library_id = (await client.get("/web/libraries")).json()[0]["id"]
    item = await client.post(
        f"/web/libraries/{library_id}/items",
        json={"itemType": "book"},
        headers=csrf_headers(client),
    )
    key, version = item.json()["key"], item.json()["version"]

    response = await client.patch(
        f"/web/libraries/{library_id}/items/{key}",
        content=(
            f'{{"version": {version}, "creators": '
            '[{"creatorType": "author", "firstName": NaN, "lastName": "Lovelace"}]}'
        ),
        headers=csrf_headers(client) | {"Content-Type": "application/json"},
    )

    assert response.status_code == 400
    assert "JSON Error: Syntax error, malformed JSON" in response.text


def test_every_route_with_a_json_body_reads_it_by_those_rules() -> None:
    """A router made without ``route_class=JsonRoute`` would read NaN again."""
    plain = [
        route.path
        for module in pkgutil.iter_modules(routes.__path__)
        for route in importlib.import_module(f"{routes.__name__}.{module.name}").router.routes
        if isinstance(route, APIRoute)
        and route.body_field is not None
        and not isinstance(route.body_field.field_info, params.Form)
        and not isinstance(route, JsonRoute)
    ]

    assert plain == []


async def test_control_characters_are_removed_from_every_string(
    client: httpx2.AsyncClient, library: Library
) -> None:
    """As upstream's ``cleanStringRecursive`` removes them (general.test.js).

    Kept, they made the Atom feed and ``content=bib`` malformed XML. Tab and
    line feed stay; carriage return and DEL go with the rest.
    """
    response = await client.post(
        "/users/1/items",
        headers=JSON,
        json=[
            {
                "itemType": "book",
                "title": "A\x00A",
                "abstractNote": "one\ttwo\r\nthree\x7f\x1f",
                "creators": [{"creatorType": "author", "name": "B\x01B"}],
                "tags": [{"tag": "C\x02C"}],
            }
        ],
    )

    data = response.json()["successful"]["0"]["data"]
    assert data["title"] == "AA"
    assert data["abstractNote"] == "one\ttwo\nthree"
    assert data["creators"][0]["name"] == "BB"
    assert data["tags"][0]["tag"] == "CC"
    feed = await client.get(f"/users/1/items/{data['key']}?format=atom", headers=JSON)
    ElementTree.fromstring(feed.content)


class TestHowManyValues:
    """A body of ``[]`` inside the size limit became gigabytes of objects."""

    def test_a_body_of_nothing_but_brackets_is_refused(self) -> None:
        with pytest.raises(RequestTooLargeError):
            decode(b"[" + b"[]," * 50 + b"[]]", max_values=50)

    @pytest.mark.parametrize("body", [b"[1,2,3]", b'{"a":1,"b":2,"c":3}', b"[[],[],[]]"])
    def test_every_value_counts(self, body: bytes) -> None:
        with pytest.raises(RequestTooLargeError):
            decode(body, max_values=3)

    def test_what_a_string_says_does_not(self) -> None:
        text = 'a, [b], {c}, \\"d\\", ' * 100
        assert decode(f'["{text}"]'.encode(), max_values=5) == [text.replace("\\", "")]

    @pytest.mark.parametrize("body", [b'["' + b'\\"' * 500_000, b'"' * 1_000_001])
    def test_a_string_left_open_is_read_once(self, body: bytes) -> None:
        with pytest.raises(InvalidInputError):
            decode(body + b"," * 60, max_values=50)

    async def test_an_api_body_is_answered_413(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        body = b"[" + b"[]," * jsonbody.MAX_VALUES + b"[]]"
        response = await client.post("/users/1/items", headers=JSON, content=body)

        assert response.status_code == 413

    async def test_so_is_one_of_the_browser_s_from_anybody(
        self, client: httpx2.AsyncClient
    ) -> None:
        body = b'{"items": [' + b"[]," * jsonbody.MAX_WEB_VALUES + b"[]]}"
        response = await client.post(
            "/web/libraries/1/items", headers={"Content-Type": "application/json"}, content=body
        )

        assert response.status_code == 413
