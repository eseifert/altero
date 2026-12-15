"""JSON responses are written by esjson, byte for byte as Starlette writes them."""

import math
import re
from pathlib import Path

import pytest
from starlette.responses import JSONResponse as StarletteJSONResponse

from altero.api.jsonresponse import JSONResponse
from altero.app import create_app
from altero.settings import Settings

SOURCE = Path(__file__).resolve().parents[1] / "src" / "altero"

PAYLOAD = {
    "key": "ABCD2345",
    "version": 12,
    "data": {
        "title": 'Über die Analytische Maschine — 数据, naïve \u2028 \x7f \x01 "quoted" \\ /',
        "creators": [{"creatorType": "author", "firstName": "Ada", "lastName": "Lovelace"}],
        "tags": [],
        "relations": {},
        "deleted": True,
        "parentItem": None,
    },
    "meta": {"numChildren": 0, "score": 0.1, "big": 10**30, "exponent": 1e16},
    3: "a key that is not text",
}


def test_a_body_is_what_starlette_writes() -> None:
    assert JSONResponse(PAYLOAD).body == StarletteJSONResponse(PAYLOAD).body


@pytest.mark.parametrize(
    ("value", "error"),
    [
        (math.nan, ValueError),
        (math.inf, ValueError),
        ("\ud800", UnicodeEncodeError),
        ({"note": "half \udc00 a pair"}, UnicodeEncodeError),
    ],
)
def test_what_starlette_refuses_is_refused_alike(value: object, error: type[Exception]) -> None:
    """NaN is not JSON, and a lone surrogate is not UTF-8: Starlette raises for
    both, and esjson's own writer would have written the surrogate."""
    with pytest.raises(error) as starlette:
        StarletteJSONResponse(value)
    with pytest.raises(error) as ours:
        JSONResponse(value)

    assert str(ours.value) == str(starlette.value)


def test_every_module_answers_with_this_class() -> None:
    elsewhere = [
        str(path.relative_to(SOURCE))
        for path in SOURCE.rglob("*.py")
        if re.search(
            r"^from (starlette|fastapi)\.responses import [^\n]*\bJSONResponse\b",
            path.read_text(),
            re.MULTILINE,
        )
        and path.name != "jsonresponse.py"
    ]

    assert elsewhere == []


def test_routes_returning_plain_values_answer_with_it() -> None:
    app = create_app(Settings(database_url="sqlite+aiosqlite://"))

    assert app.router.default_response_class is JSONResponse
