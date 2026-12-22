"""Annotation properties, held to upstream's ``setAnnotationField``.

altero stored any type, colour, sort index and text it was sent, so an
annotation no reader could draw was synced to every client of the library.
"""

from typing import Any

import httpx2
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from altero.models import Library, LibraryType
from altero.services.auth import get_library
from tests.factories import make_api_key, make_user

KEY = "P9NiFoyLeZu2bZNvvuQPDWsd"
JSON = {"Zotero-API-Key": KEY, "Content-Type": "application/json"}


@pytest.fixture
async def library(session: AsyncSession) -> Library:
    await make_user(session, user_id=1)
    await make_api_key(session, key=KEY, user_id=1)
    library = await get_library(session, LibraryType.USER, 1)
    await session.commit()
    return library


async def post(client: httpx2.AsyncClient, item: dict[str, Any]) -> dict[str, Any]:
    response = await client.post("/users/1/items", headers=JSON, json=[item])
    assert response.status_code == 200, response.text
    return dict(response.json())


async def made(client: httpx2.AsyncClient, item: dict[str, Any]) -> str:
    body = await post(client, item)
    assert body["failed"] == {}, body["failed"]
    return str(body["successful"]["0"]["key"])


@pytest.fixture
async def pdf(client: httpx2.AsyncClient, library: Library) -> str:
    book = await made(client, {"itemType": "book"})
    return await made(
        client,
        {
            "itemType": "attachment",
            "linkMode": "imported_file",
            "parentItem": book,
            "contentType": "application/pdf",
        },
    )


def highlight(parent: str, **changes: Any) -> dict[str, Any]:
    return {
        "itemType": "annotation",
        "parentItem": parent,
        "annotationType": "highlight",
        "annotationText": "text",
        "annotationColor": "#ffd400",
        "annotationSortIndex": "00000|000000|00000",
        "annotationPosition": "{}",
    } | changes


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"annotationType": "circle"}, "annotationType must be"),
        ({"annotationColor": "red"}, "annotationColor must be a hex color"),
        ({"annotationColor": "#FFD400"}, "annotationColor must be a hex color"),
        ({"annotationSortIndex": "1"}, "Invalid sortIndex '1'"),
        ({"annotationComment": ["x"]}, "annotationComment must be a string"),
        ({"annotationPageLabel": "x" * 51}, "Annotation page label is too long"),
        ({"annotationPosition": "x" * 65536}, "Annotation position is too long"),
        (
            {"annotationType": "image", "annotationText": "x"},
            "'annotationText' can only be set for highlight and underline annotations",
        ),
    ],
)
async def test_what_no_reader_writes_is_refused(
    client: httpx2.AsyncClient, pdf: str, changes: dict[str, Any], message: str
) -> None:
    body = await post(client, highlight(pdf, **changes))

    assert body["failed"]["0"]["code"] == 400
    assert body["failed"]["0"]["message"].startswith(message)


async def test_long_text_is_cut_rather_than_refused(client: httpx2.AsyncClient, pdf: str) -> None:
    body = await post(client, highlight(pdf, annotationText="x" * 8000))

    assert body["successful"]["0"]["data"]["annotationText"] == "x" * 7500


async def test_a_new_annotation_without_a_colour_is_yellow(
    client: httpx2.AsyncClient, pdf: str
) -> None:
    body = await post(client, highlight(pdf, annotationColor=""))

    assert body["successful"]["0"]["data"]["annotationColor"] == "#ffd400"


class TestClientsTooOldToShowOne:
    """Upstream marks what schema 28 had no annotation for with ``invalidProp``,
    a property such a client does not know, so it asks its user to upgrade
    rather than storing an annotation it would draw wrongly."""

    async def annotation_data(
        self, client: httpx2.AsyncClient, key: str, schema: str
    ) -> dict[str, Any]:
        response = await client.get(
            f"/users/1/items/{key}", headers=JSON | {"Zotero-Schema-Version": schema}
        )
        assert response.status_code == 200
        return dict(response.json()["data"])

    async def test_an_annotation_on_an_epub(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        book = await made(client, {"itemType": "book"})
        epub = await made(
            client,
            {
                "itemType": "attachment",
                "linkMode": "imported_file",
                "parentItem": book,
                "contentType": "application/epub+zip",
            },
        )
        key = await made(client, highlight(epub, annotationSortIndex="00050|00013029"))

        assert (await self.annotation_data(client, key, "28"))["invalidProp"] == 1
        assert "invalidProp" not in await self.annotation_data(client, key, "29")

    async def test_an_underline(self, client: httpx2.AsyncClient, pdf: str) -> None:
        key = await made(client, highlight(pdf, annotationType="underline"))

        assert (await self.annotation_data(client, key, "28"))["invalidProp"] == 1

    async def test_a_highlight_on_a_pdf_is_left_alone(
        self, client: httpx2.AsyncClient, pdf: str
    ) -> None:
        key = await made(client, highlight(pdf))

        assert "invalidProp" not in await self.annotation_data(client, key, "28")


class TestClientsTooOldForAField:
    async def test_an_empty_field_is_left_out(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        """Zotero 7.0.20 refuses an item with a field its schema lacks, which
        an item made from ``/items/new`` has, empty, for every newer field."""
        template = (await client.get("/items/new?itemType=book")).json()
        key = await made(client, template | {"title": "Kept", "extra": ""})

        async def fields(schema: str) -> dict[str, Any]:
            headers = JSON | {"Zotero-Schema-Version": schema}
            response = await client.get(f"/users/1/items/{key}", headers=headers)
            return dict(response.json()["data"])

        old, new = await fields("33"), await fields("40")

        assert "citationKey" not in old
        assert (old["title"], old["extra"]) == ("Kept", "")
        assert old["creators"] == []
        assert new["citationKey"] == ""
