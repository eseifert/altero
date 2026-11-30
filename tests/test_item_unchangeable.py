"""What an existing item cannot change.

Upstream refuses, with a 400, a write that changes an annotation's type -- other
than between a highlight and an underline, which Read Aloud switches -- and one
that changes an attachment's link mode. The desktop client refuses the same
changes before it uploads, so only another client meets these answers.

Only what a write names is asked about: a partial update that leaves the
property out goes through.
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


async def post(client: httpx2.AsyncClient, *objects: dict[str, Any]) -> dict[str, Any]:
    response = await client.post("/users/1/items", headers=JSON, json=list(objects))
    assert response.status_code == 200, response.text
    return dict(response.json())


async def made(client: httpx2.AsyncClient, item: dict[str, Any]) -> tuple[str, int]:
    """Create ``item`` and return its key and version."""
    body = await post(client, item)
    assert body["failed"] == {}, body["failed"]
    created = body["successful"]["0"]
    return str(created["key"]), int(created["version"])


async def pdf(client: httpx2.AsyncClient, link_mode: str = "imported_file") -> tuple[str, int]:
    return await made(
        client,
        {"itemType": "attachment", "linkMode": link_mode, "contentType": "application/pdf"},
    )


def annotation(parent: str, annotation_type: str) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "itemType": "annotation",
        "parentItem": parent,
        "annotationType": annotation_type,
        "annotationColor": "#ffd400",
        "annotationSortIndex": "00001|000000|00000",
        "annotationPosition": '{"pageIndex":0,"rects":[[0,0,1,1]]}',
    }
    if annotation_type in ("highlight", "underline"):
        payload["annotationText"] = "a passage"
    return payload


async def patch(
    client: httpx2.AsyncClient, key: str, version: int, body: dict[str, Any]
) -> httpx2.Response:
    return await client.patch(
        f"/users/1/items/{key}",
        headers={**JSON, "If-Unmodified-Since-Version": str(version)},
        json=body,
    )


async def stored(client: httpx2.AsyncClient, key: str) -> dict[str, Any]:
    response = await client.get(f"/users/1/items/{key}", headers=JSON)
    return dict(response.json()["data"])


class TestAnnotationType:
    @pytest.mark.parametrize(
        ("before", "after"), [("highlight", "underline"), ("underline", "highlight")]
    )
    async def test_a_highlight_and_an_underline_switch(
        self, client: httpx2.AsyncClient, library: Library, before: str, after: str
    ) -> None:
        parent, _ = await pdf(client)
        key, version = await made(client, annotation(parent, before))

        response = await patch(client, key, version, {"annotationType": after})

        assert response.status_code == 204, response.text
        assert (await stored(client, key))["annotationType"] == after

    @pytest.mark.parametrize(
        ("before", "after"),
        [("highlight", "ink"), ("underline", "note"), ("note", "highlight"), ("ink", "image")],
    )
    async def test_any_other_change_is_refused(
        self, client: httpx2.AsyncClient, library: Library, before: str, after: str
    ) -> None:
        parent, _ = await pdf(client)
        key, version = await made(client, annotation(parent, before))

        response = await patch(client, key, version, {"annotationType": after})

        assert response.status_code == 400
        assert response.text == (
            f"Cannot change existing annotationType for item {library.id}/{key}"
        )
        assert (await stored(client, key))["annotationType"] == before

    async def test_a_refused_change_in_a_batch_fails_that_object_alone(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        parent, _ = await pdf(client)
        key, version = await made(client, annotation(parent, "note"))

        body = await post(
            client,
            {"key": key, "version": version, "annotationType": "ink"},
            {"itemType": "book", "title": "Unrelated"},
        )

        assert body["failed"]["0"]["code"] == 400
        assert "1" in body["successful"]

    async def test_restating_the_type_or_leaving_it_out_is_not_a_change(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        parent, _ = await pdf(client)
        key, version = await made(client, annotation(parent, "ink"))

        restated = await patch(
            client, key, version, {"annotationType": "ink", "annotationComment": "one"}
        )
        assert restated.status_code == 204, restated.text
        version = int(restated.headers["Last-Modified-Version"])

        omitted = await patch(client, key, version, {"annotationComment": "two"})
        assert omitted.status_code == 204, omitted.text


class TestLinkMode:
    async def test_a_change_is_refused(self, client: httpx2.AsyncClient, library: Library) -> None:
        key, version = await pdf(client)

        response = await patch(client, key, version, {"linkMode": "linked_file", "path": "/a.pdf"})

        assert response.status_code == 400
        assert response.text == "Cannot change attachment linkMode"
        assert (await stored(client, key))["linkMode"] == "imported_file"

    async def test_restating_it_in_another_case_is_not_a_change(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        """Upstream compares link modes after lowering their case."""
        key, version = await pdf(client)

        response = await patch(client, key, version, {"linkMode": "IMPORTED_FILE"})

        assert response.status_code == 204, response.text

    async def test_leaving_it_out_is_not_a_change(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        key, version = await pdf(client)

        response = await patch(client, key, version, {"title": "Renamed"})

        assert response.status_code == 204, response.text
