"""The attachment file protocol."""

import asyncio
import errno
import hashlib
import io
import os
import zipfile
from collections.abc import AsyncIterator
from datetime import datetime
from pathlib import Path
from typing import IO, Any

import httpx2
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from altero.api import fileserving
from altero.api.deps import get_upload_limit
from altero.api.routes.files import FORM_FIELD_BYTES
from altero.models import Library, LibraryType, StorageDownload
from altero.services import storage
from altero.services.auth import get_library
from altero.services.storage import file_path
from altero.settings import Settings
from tests.factories import make_api_key, make_item, make_user

KEY = "P9NiFoyLeZu2bZNvvuQPDWsd"
AUTH = {"Zotero-API-Key": KEY}

CONTENT = b"Call me Ishmael. Some years ago, never mind how long precisely..."
MD5 = hashlib.md5(CONTENT, usedforsecurity=False).hexdigest()


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.sqlite'}",
        storage_path=tmp_path / "storage",
    )


@pytest.fixture
async def library(session: AsyncSession) -> Library:
    await make_user(session, user_id=1)
    await make_api_key(session, key=KEY, user_id=1)
    library = await get_library(session, LibraryType.USER, 1)
    library.version = 10
    await session.commit()
    return library


@pytest.fixture
async def attachment(session: AsyncSession, library: Library) -> str:
    await make_item(session, library, key="AAAA2345", item_type="attachment")
    return "AAAA2345"


def authorization(**overrides: object) -> dict[str, str]:
    form = {
        "md5": MD5,
        "filename": "moby.txt",
        "filesize": str(len(CONTENT)),
        "mtime": "1700000000000",
        "contentType": "text/plain",
        "charset": "utf-8",
    }
    form.update({k: str(v) for k, v in overrides.items()})
    return form


async def upload(client: httpx2.AsyncClient, key: str, content: bytes = CONTENT) -> None:
    """Run the whole three-step upload for a file."""
    authorized = await client.post(
        f"/users/1/items/{key}/file",
        headers=AUTH | {"If-None-Match": "*"},
        data=authorization(),
    )
    body = authorized.json()
    await client.post(body["url"], content=content)
    await client.post(
        f"/users/1/items/{key}/file",
        headers=AUTH | {"If-None-Match": "*"},
        data={"upload": body["uploadKey"]},
    )


@pytest.mark.parametrize("as_form", [False, True])
@pytest.mark.parametrize(
    "public_url", ["", "https://files.example.test", "https://files.example.test:8443/"]
)
async def test_file_urls_prefer_public_url_behind_a_proxy(
    app: FastAPI,
    client: httpx2.AsyncClient,
    attachment: str,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    public_url: str,
    as_form: bool,
) -> None:
    # The proxy connects over HTTP, with no trusted forwarded headers. The
    # configured external scheme and host must survive both file handoffs.
    monkeypatch.setattr(
        app.state, "settings", settings.model_copy(update={"public_url": public_url})
    )
    base = public_url.rstrip("/") or str(client.base_url).rstrip("/")
    endpoint = f"/users/1/items/{attachment}/file"
    authorized = await client.post(
        endpoint,
        headers=AUTH | {"If-None-Match": "*"},
        data=authorization(**({"params": 1} if as_form else {})),
    )
    assert authorized.status_code == 200
    body = authorized.json()
    assert body["url"] == f"{base}/storage/upload/{body['uploadKey']}"

    if as_form:
        received = await client.post(
            body["url"], data=body["params"], files={"file": ("moby.txt", CONTENT)}
        )
    else:
        received = await client.post(body["url"], content=CONTENT)
    assert received.status_code == 201
    registered = await client.post(
        endpoint,
        headers=AUTH | {"If-None-Match": "*"},
        data={"upload": body["uploadKey"]},
    )
    assert registered.status_code == 204

    redirect = await client.get(endpoint, headers=AUTH)
    assert redirect.status_code == 302
    assert redirect.headers["Location"].startswith(f"{base}/storage/download/")
    downloaded = await client.get(redirect.headers["Location"])
    assert downloaded.status_code == 200
    assert downloaded.content == CONTENT


class TestAuthorization:
    @pytest.mark.parametrize("field", ["mtime", "filesize"])
    async def test_a_number_past_64_bits_is_refused(
        self, client: httpx2.AsyncClient, attachment: str, field: str
    ) -> None:
        """Both columns are 64 bits, and binding more failed with a 500."""
        response = await client.post(
            f"/users/1/items/{attachment}/file",
            headers=AUTH | {"If-None-Match": "*"},
            data=authorization(**{field: 10**23}),
        )

        assert response.status_code == 400
        assert response.text == "Invalid filesize or mtime"

    @pytest.mark.parametrize("precondition", [{"If-Match": "0" * 32}, {"If-None-Match": "*"}])
    async def test_conflicting_file_names_its_item_version(
        self, client: httpx2.AsyncClient, attachment: str, precondition: dict[str, str]
    ) -> None:
        await upload(client, attachment)
        item = (await client.get(f"/users/1/items/{attachment}", headers=AUTH)).json()["data"]
        changed = await client.post(
            "/users/1/items",
            headers=AUTH,
            json=[{"key": "BKKK2345", "version": 0, "itemType": "book"}],
        )
        assert int(changed.headers["Last-Modified-Version"]) > item["version"]
        response = await client.post(
            f"/users/1/items/{attachment}/file",
            headers=AUTH | precondition,
            data=authorization(md5="1" * 32),
        )
        assert response.status_code == 412
        assert response.headers.get("Last-Modified-Version") == str(item["version"])

    async def test_missing_file_precondition_has_no_version(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        response = await client.post(
            f"/users/1/items/{attachment}/file",
            headers=AUTH | {"If-Match": MD5},
            data=authorization(),
        )
        assert response.status_code == 412
        assert "Last-Modified-Version" not in response.headers

    async def test_authorization_returns_upload_instructions(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        response = await client.post(
            f"/users/1/items/{attachment}/file",
            headers=AUTH | {"If-None-Match": "*"},
            data=authorization(),
        )

        assert response.status_code == 200
        body = response.json()
        assert set(body) == {"url", "contentType", "prefix", "suffix", "uploadKey"}
        # There is no storage service to wrap the file for, so it is sent bare.
        assert body["prefix"] == ""
        assert body["suffix"] == ""

    async def test_a_precondition_is_required(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        response = await client.post(
            f"/users/1/items/{attachment}/file", headers=AUTH, data=authorization()
        )

        assert response.status_code == 428

    async def test_if_none_match_fails_when_a_file_is_present(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        await upload(client, attachment)

        response = await client.post(
            f"/users/1/items/{attachment}/file",
            headers=AUTH | {"If-None-Match": "*"},
            data=authorization(md5="0" * 32),
        )

        assert response.status_code == 412

    async def test_if_match_must_name_the_current_file(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        await upload(client, attachment)

        stale = await client.post(
            f"/users/1/items/{attachment}/file",
            headers=AUTH | {"If-Match": "0" * 32},
            data=authorization(md5="1" * 32),
        )
        current = await client.post(
            f"/users/1/items/{attachment}/file",
            headers=AUTH | {"If-Match": MD5},
            data=authorization(md5="1" * 32, filesize=5),
        )

        assert stale.status_code == 412
        assert current.status_code == 200

    async def test_a_digest_with_no_bytes_is_not_a_file(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """An attachment can name a file this server has never held.

        A library migrated out of zotero.org whose files were kept on WebDAV is
        the ordinary way in: every attachment carries the digest and mtime the
        WebDAV server recorded, and none of the bytes. The client that still
        has them has to be able to send them, so the precondition has to read
        the store rather than the claim.
        """
        await make_item(
            session,
            library,
            key="WDAV2345",
            item_type="attachment",
            fields={"linkMode": "imported_file", "filename": "moby.txt", "md5": MD5},
        )
        await session.commit()

        authorized = await client.post(
            "/users/1/items/WDAV2345/file",
            headers=AUTH | {"If-None-Match": "*"},
            data=authorization(),
        )

        assert authorized.status_code == 200
        assert "uploadKey" in authorized.json()

    async def test_the_file_a_claim_outlived_can_still_be_sent(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """And the whole upload goes through, whichever precondition is used.

        `If-Match` is what a client with a stored hash sends -- it took that
        hash from the item, which is why it matches -- and `If-None-Match` what
        one without sends. Both have to end with the bytes here, or the
        attachment is one that can neither be downloaded nor repaired.
        """
        await make_item(
            session,
            library,
            key="WDAV2345",
            item_type="attachment",
            fields={"linkMode": "imported_file", "filename": "moby.txt", "md5": MD5},
        )
        await session.commit()

        matched = await client.post(
            "/users/1/items/WDAV2345/file",
            headers=AUTH | {"If-Match": MD5},
            data=authorization(),
        )
        await upload(client, "WDAV2345")

        assert matched.status_code == 200
        assert (
            await client.get("/users/1/items/WDAV2345/file", headers=AUTH, follow_redirects=True)
        ).content == CONTENT

    async def test_a_swept_file_can_be_uploaded_again(
        self, client: httpx2.AsyncClient, attachment: str, settings: Settings
    ) -> None:
        """The same state reached from the other end: the bytes went away.

        An administrator sweeping unreferenced files, a restore without them,
        a disk replaced from an old backup. `stored_file` answers 404 for these
        already; the precondition agrees rather than insisting the file is
        there.
        """
        await upload(client, attachment)
        file_path(Path(settings.storage_path), MD5).unlink()

        response = await client.post(
            f"/users/1/items/{attachment}/file",
            headers=AUTH | {"If-None-Match": "*"},
            data=authorization(),
        )

        assert response.status_code == 200
        assert "uploadKey" in response.json()

    async def test_a_known_file_needs_no_upload(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        # The same bytes attached twice are stored once.
        await make_item(session, library, key="AAAA2345", item_type="attachment")
        await make_item(session, library, key="BBBB2345", item_type="attachment")
        await upload(client, "AAAA2345")

        response = await client.post(
            "/users/1/items/BBBB2345/file",
            headers=AUTH | {"If-None-Match": "*"},
            data=authorization(),
        )

        assert response.json() == {"exists": 1}
        assert (
            await client.get("/users/1/items/BBBB2345/file", headers=AUTH, follow_redirects=True)
        ).content == CONTENT

    async def test_a_malformed_digest_is_rejected(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        response = await client.post(
            f"/users/1/items/{attachment}/file",
            headers=AUTH | {"If-None-Match": "*"},
            data=authorization(md5="nope"),
        )

        assert response.status_code == 400

    @pytest.mark.parametrize(
        ("field", "limit"), [("filename", 255), ("contentType", 255), ("charset", 64)]
    )
    async def test_a_value_too_long_to_store_is_rejected(
        self, client: httpx2.AsyncClient, attachment: str, field: str, limit: int
    ) -> None:
        """PostgreSQL failed the authorization with a 500 the client retries."""
        fitting = await client.post(
            f"/users/1/items/{attachment}/file",
            headers=AUTH | {"If-None-Match": "*"},
            data=authorization(**{field: "Ä" * limit}),
        )
        response = await client.post(
            f"/users/1/items/{attachment}/file",
            headers=AUTH | {"If-None-Match": "*"},
            data=authorization(**{field: "Ä" * (limit + 1)}),
        )

        assert fitting.status_code == 200, fitting.text
        assert response.status_code == 400
        assert response.text == f"{field} cannot be longer than {limit} characters"

    async def test_a_missing_field_is_rejected(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        form = authorization()
        del form["filename"]

        response = await client.post(
            f"/users/1/items/{attachment}/file",
            headers=AUTH | {"If-None-Match": "*"},
            data=form,
        )

        assert response.status_code == 400

    async def test_only_attachments_take_files(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="BOOK2345", item_type="book")

        response = await client.post(
            "/users/1/items/BOOK2345/file",
            headers=AUTH | {"If-None-Match": "*"},
            data=authorization(),
        )

        assert response.status_code == 400

    async def test_uploading_requires_write_permission(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_user(session, user_id=2, username="reader")
        await make_api_key(session, key="READONLY", user_id=2, library_write=False)
        library = await get_library(session, LibraryType.USER, 2)
        await make_item(session, library, key="AAAA2345", item_type="attachment")

        response = await client.post(
            "/users/2/items/AAAA2345/file",
            headers={"Zotero-API-Key": "READONLY", "If-None-Match": "*"},
            data=authorization(),
        )

        assert response.status_code == 403


class TestFormUpload:
    """The upload the mobile clients make, asking for a form with ``params=1``.

    Upstream answers that request with an S3 form, ``{url, params, uploadKey}``,
    and the Zotero iOS and Android applications send it as ``multipart/form-data``
    with the file in a part named ``file``. Neither reads ``prefix`` or ``suffix``.
    """

    async def authorize(self, client: httpx2.AsyncClient, key: str) -> dict:
        response = await client.post(
            f"/users/1/items/{key}/file",
            headers=AUTH | {"If-None-Match": "*"},
            data=authorization(params=1),
        )
        assert response.status_code == 200
        return response.json()

    async def test_asking_for_params_answers_with_a_form(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        body = await self.authorize(client, attachment)

        # Upstream's keys, in upstream's order. Of the S3 policy fields only
        # `key`, the stored digest, means anything without S3.
        assert list(body) == ["url", "params", "uploadKey"]
        assert body["params"] == {"key": MD5}

    async def test_a_known_file_still_needs_no_upload(
        self, client: httpx2.AsyncClient, attachment: str, session: AsyncSession, library: Library
    ) -> None:
        await upload(client, attachment)
        await make_item(session, library, key="BBBB2345", item_type="attachment")

        body = await self.authorize(client, "BBBB2345")

        assert body == {"exists": 1}

    async def test_a_multipart_upload_round_trips(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        body = await self.authorize(client, attachment)

        sent = await client.post(body["url"], files={"file": ("moby.txt", CONTENT, "text/plain")})
        assert sent.status_code == 201
        registered = await client.post(
            f"/users/1/items/{attachment}/file",
            headers=AUTH | {"If-None-Match": "*"},
            data={"upload": body["uploadKey"]},
        )
        assert registered.status_code == 204

        response = await client.get(
            f"/users/1/items/{attachment}/file", headers=AUTH, follow_redirects=True
        )
        assert response.content == CONTENT

    async def test_the_form_fields_are_sent_back_beside_the_file(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        body = await self.authorize(client, attachment)

        # The clients post every field of `params` before the file, as S3
        # requires. A field is not the file.
        sent = await client.post(
            body["url"],
            data=body["params"],
            files={"file": ("moby.txt", CONTENT, "text/plain")},
        )

        assert sent.status_code == 201

    async def test_pyzotero_s_upload_round_trips(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        """pyzotero takes ``key`` out of `params` and sends every field as a file part.

        Its `_upload_file` failed with a `KeyError` on empty `params` (#81).
        """
        body = await self.authorize(client, attachment)

        fields = dict(body["params"])
        parts = [("key", fields.pop("key")), *fields.items(), ("file", CONTENT)]
        sent = await client.post(body["url"], files=tuple(parts))
        assert sent.status_code == 201
        registered = await client.post(
            f"/users/1/items/{attachment}/file",
            headers=AUTH | {"If-None-Match": "*"},
            data={"upload": body["uploadKey"]},
        )
        assert registered.status_code == 204

        response = await client.get(
            f"/users/1/items/{attachment}/file", headers=AUTH, follow_redirects=True
        )
        assert response.content == CONTENT

    async def test_a_multipart_upload_is_checked_like_any_other(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        body = await self.authorize(client, attachment)

        sent = await client.post(
            body["url"], files={"file": ("moby.txt", b"x" * len(CONTENT), "text/plain")}
        )

        assert sent.status_code == 400

    async def test_a_multipart_upload_without_a_file_is_refused(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        body = await self.authorize(client, attachment)

        sent = await client.post(
            body["url"], data={"file": CONTENT.decode()}, files={"other": ("x", b"", "text/plain")}
        )

        assert sent.status_code == 400

    async def test_a_field_beside_the_file_is_held_to_a_field_s_size(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        """It was held to the upload limit, a gigabyte by default, in memory."""
        body = await self.authorize(client, attachment)

        sent = await client.post(
            body["url"],
            data={"key": "x" * (FORM_FIELD_BYTES + 1)},
            files={"file": ("moby.txt", CONTENT, "text/plain")},
        )

        assert sent.status_code == 400

    async def test_one_form_carries_the_file_and_key_alone(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        body = await self.authorize(client, attachment)

        sent = await client.post(
            body["url"],
            files=[
                ("key", ("upload", MD5.encode(), "application/octet-stream")),
                ("file", ("moby.txt", CONTENT, "text/plain")),
                ("extra", ("more.txt", CONTENT, "text/plain")),
            ],
        )

        assert sent.status_code == 400


class TestUploadAndRegistration:
    async def test_a_file_round_trips(self, client: httpx2.AsyncClient, attachment: str) -> None:
        await upload(client, attachment)

        # A download is a redirect to the bytes, as it is upstream: see
        # `TestFileDownloads` in tests/test_client_quirks.py.
        response = await client.get(
            f"/users/1/items/{attachment}/file", headers=AUTH, follow_redirects=True
        )

        assert response.status_code == 200
        assert response.content == CONTENT

    async def test_registration_records_the_file_on_the_item(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        await upload(client, attachment)

        data = (await client.get(f"/users/1/items/{attachment}", headers=AUTH)).json()["data"]

        assert data["md5"] == MD5
        assert data["filename"] == "moby.txt"
        assert data["contentType"] == "text/plain"
        # A number, as upstream serves it, though it is stored as text like
        # every other field value. See `TestAttachmentModificationTime` in
        # `test_client_quirks.py` for what reads it and why the type matters.
        assert data["mtime"] == 1700000000000

    async def test_bytes_that_do_not_match_the_digest_are_refused(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        authorized = (
            await client.post(
                f"/users/1/items/{attachment}/file",
                headers=AUTH | {"If-None-Match": "*"},
                data=authorization(),
            )
        ).json()

        response = await client.post(authorized["url"], content=b"x" * len(CONTENT))

        assert response.status_code == 400

    async def test_bytes_of_the_wrong_length_are_refused(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        authorized = (
            await client.post(
                f"/users/1/items/{attachment}/file",
                headers=AUTH | {"If-None-Match": "*"},
                data=authorization(),
            )
        ).json()

        response = await client.post(authorized["url"], content=b"short")

        assert response.status_code == 400

    async def test_registering_before_the_bytes_arrive_is_refused(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        authorized = (
            await client.post(
                f"/users/1/items/{attachment}/file",
                headers=AUTH | {"If-None-Match": "*"},
                data=authorization(),
            )
        ).json()

        response = await client.post(
            f"/users/1/items/{attachment}/file",
            headers=AUTH | {"If-None-Match": "*"},
            data={"upload": authorized["uploadKey"]},
        )

        assert response.status_code == 400

    async def test_an_unknown_upload_key_is_a_404(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        response = await client.post(
            f"/users/1/items/{attachment}/file",
            headers=AUTH | {"If-None-Match": "*"},
            data={"upload": "nosuchkey"},
        )

        assert response.status_code == 404

    async def test_an_item_can_be_deleted_while_an_upload_is_authorized(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        # The authorization outlives the request that granted it and names the
        # item, so an item deleted between the first step and the third has to
        # take it along.
        await client.post(
            f"/users/1/items/{attachment}/file",
            headers=AUTH | {"If-None-Match": "*"},
            data=authorization(),
        )

        response = await client.delete(
            f"/users/1/items/{attachment}",
            headers=AUTH | {"If-Unmodified-Since-Version": "10"},
        )

        assert response.status_code == 204

    async def _sent(
        self, client: httpx2.AsyncClient, key: str, content: bytes, precondition: dict[str, str]
    ) -> str:
        """Authorize ``content`` under ``precondition`` and send it; return its upload key."""
        md5 = hashlib.md5(content, usedforsecurity=False).hexdigest()
        authorized = await client.post(
            f"/users/1/items/{key}/file",
            headers=AUTH | precondition,
            data=authorization(md5=md5, filesize=len(content)),
        )
        assert authorized.status_code == 200
        body = authorized.json()
        assert (await client.post(body["url"], content=content)).status_code == 201
        return str(body["uploadKey"])

    async def _registered_md5(self, client: httpx2.AsyncClient, key: str) -> str | None:
        response = await client.get(f"/users/1/items/{key}", headers=AUTH)
        return response.json()["data"].get("md5")

    async def test_registration_requires_a_precondition(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        upload_key = await self._sent(client, attachment, CONTENT, {"If-None-Match": "*"})

        response = await client.post(
            f"/users/1/items/{attachment}/file", headers=AUTH, data={"upload": upload_key}
        )

        assert response.status_code == 428
        assert await self._registered_md5(client, attachment) is None

    async def test_a_second_first_file_is_refused(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        # Two clients both found no file and both sent one. The second to
        # register is told the file exists now, as upstream tells it, rather
        # than replacing the first unseen.
        precondition = {"If-None-Match": "*"}
        first = await self._sent(client, attachment, CONTENT, precondition)
        second = await self._sent(client, attachment, b"another file", precondition)

        won = await client.post(
            f"/users/1/items/{attachment}/file",
            headers=AUTH | precondition,
            data={"upload": first},
        )
        lost = await client.post(
            f"/users/1/items/{attachment}/file",
            headers=AUTH | precondition,
            data={"upload": second},
        )

        assert won.status_code == 204
        assert lost.status_code == 412
        item = (await client.get(f"/users/1/items/{attachment}", headers=AUTH)).json()
        assert lost.headers["Last-Modified-Version"] == str(item["version"])
        assert item["data"]["md5"] == MD5

    async def test_a_replacement_of_a_replaced_file_is_refused(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        await upload(client, attachment)
        precondition = {"If-Match": MD5}
        first = await self._sent(client, attachment, b"edited here", precondition)
        second = await self._sent(client, attachment, b"edited there", precondition)

        won = await client.post(
            f"/users/1/items/{attachment}/file",
            headers=AUTH | precondition,
            data={"upload": first},
        )
        lost = await client.post(
            f"/users/1/items/{attachment}/file",
            headers=AUTH | precondition,
            data={"upload": second},
        )

        assert (won.status_code, lost.status_code) == (204, 412)
        expected = hashlib.md5(b"edited here", usedforsecurity=False).hexdigest()
        assert await self._registered_md5(client, attachment) == expected

    async def test_registration_advances_the_version(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        before = (await client.get(f"/users/1/items/{attachment}", headers=AUTH)).json()
        await upload(client, attachment)
        after = (await client.get(f"/users/1/items/{attachment}", headers=AUTH)).json()

        assert after["version"] > before["version"]


KEY_IN_URL = (
    "API keys cannot be passed in the URL for file requests. Use the Zotero-API-Key header."
)


class TestTheKeyStaysOutOfFileUrls:
    """A file URL is easily shared, so it may not carry a key (upstream a30cfee)."""

    ROUTES = (("file", 302), ("file/view", 200), ("file/content", 200))

    @pytest.mark.parametrize(("route", "status"), ROUTES)
    async def test_a_key_in_the_url_is_refused(
        self, client: httpx2.AsyncClient, attachment: str, route: str, status: int
    ) -> None:
        await upload(client, attachment)
        url = f"/users/1/items/{attachment}/{route}"

        alone = await client.get(f"{url}?key={KEY}")
        beside_the_header = await client.get(f"{url}?key={KEY}", headers=AUTH)
        # Refused before the key is looked up, as upstream refuses it.
        unknown = await client.get(f"{url}?key={'X' * 24}")
        header = await client.get(url, headers=AUTH)

        for refused in (alone, beside_the_header, unknown):
            assert refused.status_code == 400
            assert refused.text == KEY_IN_URL
            assert "location" not in refused.headers
        assert header.status_code == status

    async def test_an_upload_authorization_is_refused(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        response = await client.post(
            f"/users/1/items/{attachment}/file?key={KEY}",
            headers={"If-None-Match": "*"},
            data=authorization(),
        )

        assert response.status_code == 400
        assert response.text == KEY_IN_URL

    async def test_a_group_file_is_refused(self, client: httpx2.AsyncClient) -> None:
        response = await client.get(f"/groups/1/items/AAAA2345/file/view?key={KEY}")

        assert response.status_code == 400
        assert response.text == KEY_IN_URL

    async def test_other_requests_still_take_it(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        item = await client.get(f"/users/1/items/{attachment}?key={KEY}")
        listing = await client.get(f"/users/1/items?key={KEY}")

        assert (item.status_code, listing.status_code) == (200, 200)


class TestTheBytesOnTheWayIn:
    """A file is written as it arrives, and checked before the library is locked."""

    async def _authorized(self, client: httpx2.AsyncClient, key: str) -> dict:
        response = await client.post(
            f"/users/1/items/{key}/file",
            headers=AUTH | {"If-None-Match": "*"},
            data=authorization(),
        )
        return dict(response.json())

    async def test_the_body_is_never_read_whole(
        self,
        client: httpx2.AsyncClient,
        settings: Settings,
        attachment: str,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A gigabyte upload held in memory is a gigabyte of memory per client."""
        from starlette.requests import Request

        async def whole(self: Request) -> bytes:
            raise AssertionError("the upload was read into memory whole")

        authorized = await self._authorized(client, attachment)
        monkeypatch.setattr(Request, "body", whole)

        async def chunks() -> AsyncIterator[bytes]:
            for index in range(0, len(CONTENT), 7):
                yield CONTENT[index : index + 7]

        response = await client.post(authorized["url"], content=chunks())

        assert response.status_code == 201
        assert file_path(settings.storage_path, MD5).read_bytes() == CONTENT

    @pytest.mark.parametrize("as_form", [False, True])
    async def test_no_connection_is_held_while_the_bytes_arrive(
        self, client: httpx2.AsyncClient, app: FastAPI, attachment: str, as_form: bool
    ) -> None:
        """A slow upload would otherwise hold a pooled connection for as long as
        its client takes, and fifteen of them stall every other request."""
        authorized = await self._authorized(client, attachment)
        pool = app.state.database.engine.sync_engine.pool
        before = pool.checkedout()
        held: list[int] = []

        async def chunks() -> AsyncIterator[bytes]:
            held.append(pool.checkedout())
            yield CONTENT

        if as_form:
            # The mobile applications' form: the part arrives with the body.
            boundary = "altero-boundary"
            body = (
                (
                    f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
                    f'filename="moby.txt"\r\n\r\n'
                ).encode()
                + CONTENT
                + f"\r\n--{boundary}--\r\n".encode()
            )

            async def form() -> AsyncIterator[bytes]:
                held.append(pool.checkedout())
                yield body

            response = await client.post(
                authorized["url"],
                content=form(),
                headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            )
        else:
            response = await client.post(authorized["url"], content=chunks())

        assert response.status_code == 201
        assert held == [before]
        registered = await client.post(
            f"/users/1/items/{attachment}/file",
            headers=AUTH | {"If-None-Match": "*"},
            data={"upload": authorized["uploadKey"]},
        )
        assert registered.status_code == 204

    async def test_a_declared_size_over_the_limit_is_refused_unread(
        self, client: httpx2.AsyncClient, app: FastAPI, attachment: str
    ) -> None:
        authorized = await self._authorized(client, attachment)
        app.dependency_overrides[get_upload_limit] = lambda: 10
        sent: list[bytes] = []

        async def body() -> AsyncIterator[bytes]:
            for chunk in (CONTENT[:20], CONTENT[20:]):
                sent.append(chunk)
                yield chunk

        response = await client.post(
            authorized["url"],
            content=body(),
            headers={"Content-Length": str(len(CONTENT))},
        )

        assert response.status_code == 413
        assert len(sent) <= 1

    async def test_too_many_bytes_leave_nothing_behind(
        self, client: httpx2.AsyncClient, settings: Settings, attachment: str
    ) -> None:
        authorized = await self._authorized(client, attachment)

        response = await client.post(authorized["url"], content=CONTENT + b"and then some")

        assert response.status_code == 400
        assert f"got {len(CONTENT) + 13}" in response.text
        directory = file_path(settings.storage_path, MD5).parent
        assert not directory.exists() or not list(directory.iterdir())

    async def test_the_stored_file_is_checked_before_the_library_is_locked(
        self, client: httpx2.AsyncClient, attachment: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Hashing a large file under the lock holds up every other writer."""
        from altero.services import writes

        order: list[str] = []
        authorized = await self._authorized(client, attachment)
        await client.post(authorized["url"], content=CONTENT)

        lock, confirm = writes.lock_library, storage._confirm_stored_file

        async def locking(*args: Any, **kwargs: Any) -> Any:
            order.append("lock")
            return await lock(*args, **kwargs)

        async def confirming(*args: Any, **kwargs: Any) -> Any:
            order.append("confirm")
            return await confirm(*args, **kwargs)

        monkeypatch.setattr(writes, "lock_library", locking)
        monkeypatch.setattr(storage, "_confirm_stored_file", confirming)
        response = await client.post(
            f"/users/1/items/{attachment}/file",
            headers=AUTH | {"If-None-Match": "*"},
            data={"upload": authorized["uploadKey"]},
        )

        assert response.status_code == 204
        assert order == ["confirm", "lock"]

    async def test_a_consumed_registration_is_not_found(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        authorized = await self._authorized(client, attachment)
        await client.post(authorized["url"], content=CONTENT)
        register = {"upload": authorized["uploadKey"]}
        headers = AUTH | {"If-None-Match": "*"}

        first = await client.post(
            f"/users/1/items/{attachment}/file", headers=headers, data=register
        )
        again = await client.post(
            f"/users/1/items/{attachment}/file", headers=headers, data=register
        )

        assert (first.status_code, again.status_code) == (204, 404)


class TestTheConnectionIsNotHeldForTheDownload:
    async def test_the_session_is_closed_before_the_bytes_are_sent(
        self,
        app: Any,
        client: httpx2.AsyncClient,
        attachment: str,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A gigabyte download would otherwise hold a pooled connection for as long
        as it takes -- on PostgreSQL idle in a transaction, on SQLite pinning a
        snapshot -- and fifteen slow ones would stall every other request."""
        from starlette.responses import FileResponse

        await upload(client, attachment)
        held: list[int] = []
        send = FileResponse.__call__

        async def sending(self: FileResponse, *args: Any, **kwargs: Any) -> None:
            held.append(app.state.database.engine.sync_engine.pool.checkedout())
            await send(self, *args, **kwargs)

        monkeypatch.setattr(FileResponse, "__call__", sending)
        # The test's own session holds whatever it holds; the request may add none.
        before = app.state.database.engine.sync_engine.pool.checkedout()
        response = await client.get(
            f"/users/1/items/{attachment}/file", headers=AUTH, follow_redirects=True
        )

        assert response.content == CONTENT
        assert held == [before]


class TestDownload:
    async def test_an_item_without_a_file_is_a_404(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        assert (
            await client.get(f"/users/1/items/{attachment}/file", headers=AUTH)
        ).status_code == 404

    async def test_the_view_route_serves_the_same_bytes(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        await upload(client, attachment)

        response = await client.get(f"/users/1/items/{attachment}/file/view", headers=AUTH)

        assert response.status_code == 200
        assert response.content == CONTENT
        assert "text/plain" in response.headers["content-type"]

    async def test_downloading_requires_authorisation(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        await upload(client, attachment)

        assert (await client.get(f"/users/1/items/{attachment}/file")).status_code == 403

    async def test_a_file_missing_from_disk_is_a_404(
        self, client: httpx2.AsyncClient, attachment: str, settings: Settings
    ) -> None:
        await upload(client, attachment)
        (settings.storage_path / MD5[:2] / MD5).unlink()

        response = await client.get(f"/users/1/items/{attachment}/file", headers=AUTH)

        assert response.status_code == 404


class TestDownloadPermission:
    """Where the redirect leads, and what reaching it takes.

    The client does not follow this redirect. It reads the three `Zotero-File-*`
    headers off the 302 and then makes a second, *fresh* request for the
    location, carrying none of the first request's headers -- see
    `Zotero.HTTP.download` in `zfs.js`, which is passed no `headers` at all.
    So the location has to authorize itself, and it does it the way
    `/storage/upload/<key>` does in the other direction: the key in the path is
    the credential, it names one file, and it expires.
    """

    async def test_the_location_is_reachable_with_no_headers_at_all(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        await upload(client, attachment)

        redirect = await client.get(f"/users/1/items/{attachment}/file", headers=AUTH)
        assert redirect.status_code == 302

        # No AUTH: this is the request the client actually makes.
        bytes_response = await client.get(redirect.headers["location"])

        assert bytes_response.status_code == 200
        assert bytes_response.content == CONTENT

    async def test_handing_one_out_clears_the_expired_ones(
        self,
        client: httpx2.AsyncClient,
        session: AsyncSession,
        library: Library,
        attachment: str,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """One is written per file a sync fetches, and retention is off by default."""
        from datetime import UTC, timedelta

        await upload(client, attachment)
        item = await make_item(session, library, key="SPENT234", item_type="attachment")
        session.add(
            StorageDownload(
                key="spent",
                item_id=item.id,
                library_id=library.id,
                md5=MD5,
                expires=datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=1),
            )
        )
        await session.commit()
        monkeypatch.setattr(storage, "_purged_at", float("-inf"))

        await client.get(f"/users/1/items/{attachment}/file", headers=AUTH)

        keys = set(await session.scalars(select(StorageDownload.key)))
        assert "spent" not in keys
        assert len(keys) == 1

    async def test_the_location_carries_no_api_key(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        # A key grants the whole account and never expires; every reverse proxy
        # writes the request line to its access log.
        await upload(client, attachment)

        redirect = await client.get(f"/users/1/items/{attachment}/file", headers=AUTH)

        assert KEY not in redirect.headers["location"]
        assert redirect.headers["cache-control"] == "no-store"

    async def test_the_permission_is_not_an_api_key(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        # It opens one file and nothing else, which is the whole point of it
        # being something other than the key.
        await upload(client, attachment)
        redirect = await client.get(f"/users/1/items/{attachment}/file", headers=AUTH)
        permission = redirect.headers["location"].rsplit("/", 1)[-1]

        assert (await client.get("/users/1/items", params={"key": permission})).status_code == 403
        assert (
            await client.get(
                f"/users/1/items/{attachment}/file", headers={"Zotero-API-Key": permission}
            )
        ).status_code == 403

    async def test_it_can_be_spent_more_than_once(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        # `Zotero.HTTP.download` retries the same URL after a 5xx or a dropped
        # connection. One-shot would turn every such retry into a failed sync.
        await upload(client, attachment)
        location = (await client.get(f"/users/1/items/{attachment}/file", headers=AUTH)).headers[
            "location"
        ]

        assert (await client.get(location)).status_code == 200
        assert (await client.get(location)).status_code == 200

    async def test_an_expired_permission_opens_nothing(
        self, client: httpx2.AsyncClient, session: AsyncSession, attachment: str
    ) -> None:
        await upload(client, attachment)
        location = (await client.get(f"/users/1/items/{attachment}/file", headers=AUTH)).headers[
            "location"
        ]

        await session.execute(
            update(StorageDownload).values(expires=datetime(2020, 1, 1, tzinfo=None))
        )
        await session.commit()

        assert (await client.get(location)).status_code == 404

    async def test_a_permission_nobody_issued_opens_nothing(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        await upload(client, attachment)

        assert (await client.get("/storage/download/" + "X" * 24)).status_code == 404

    async def test_it_does_not_follow_the_item_to_another_file(
        self, client: httpx2.AsyncClient, session: AsyncSession, attachment: str
    ) -> None:
        # The 302 promised a digest in `Zotero-File-MD5`. Serving whatever the
        # attachment holds later would break that promise silently.
        await upload(client, attachment)
        location = (await client.get(f"/users/1/items/{attachment}/file", headers=AUTH)).headers[
            "location"
        ]

        replacement = b"Call me something else entirely."
        authorized = (
            await client.post(
                f"/users/1/items/{attachment}/file",
                headers=AUTH | {"If-Match": MD5},
                data=authorization(
                    md5=hashlib.md5(replacement, usedforsecurity=False).hexdigest(),
                    filesize=len(replacement),
                ),
            )
        ).json()
        await client.post(authorized["url"], content=replacement)
        await client.post(
            f"/users/1/items/{attachment}/file",
            headers=AUTH | {"If-Match": MD5},
            data={"upload": authorized["uploadKey"]},
        )

        assert (await client.get(location)).status_code == 404

    async def test_deleting_the_item_takes_its_permissions(
        self, client: httpx2.AsyncClient, session: AsyncSession, attachment: str
    ) -> None:
        # The row names the item by id, so leaving one behind fails the foreign
        # key on the way out.
        await upload(client, attachment)
        location = (await client.get(f"/users/1/items/{attachment}/file", headers=AUTH)).headers[
            "location"
        ]

        version = (await client.get(f"/users/1/items/{attachment}", headers=AUTH)).headers[
            "Last-Modified-Version"
        ]
        deleted = await client.delete(
            f"/users/1/items/{attachment}",
            headers=AUTH | {"If-Unmodified-Since-Version": version},
        )
        assert deleted.status_code == 204

        assert await session.scalar(select(func.count()).select_from(StorageDownload)) == 0
        assert (await client.get(location)).status_code == 404


@pytest.fixture
def store(tmp_path: Path) -> Path:
    """A file store of this test's own, where the settings fixture puts one."""
    return tmp_path / "storage"


class _HalfWritten:
    """A file that takes half of what it is given and then gives up.

    What a full disk looks like from inside `store_file`: what was written
    stays written, and the failure arrives before anything is moved.
    """

    def __init__(self, handle: IO[bytes]) -> None:
        self._handle = handle

    def __enter__(self) -> _HalfWritten:
        return self

    def __exit__(self, *exception: object) -> None:
        self._handle.close()

    def close(self) -> None:
        self._handle.close()

    def fileno(self) -> int:
        return self._handle.fileno()

    def flush(self) -> None:
        self._handle.flush()

    def write(self, body: bytes) -> int:
        self._handle.write(body[: len(body) // 2])
        self._handle.flush()
        raise OSError(errno.ENOSPC, "No space left on device")


def half_writes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make every write into the store stop half way through."""
    opened = os.fdopen

    def fdopen(descriptor: int, mode: str) -> _HalfWritten:
        return _HalfWritten(opened(descriptor, mode))

    monkeypatch.setattr(storage.os, "fdopen", fdopen)


def refuse(*arguments: object, **named: object) -> None:
    """Fail the way a remote mount does: at the last step, having said nothing."""
    raise OSError(errno.EIO, "Input/output error")


class TestAtomicWrites:
    """A file is in the store whole or not at all.

    Everything downstream asks `Path.is_file` and believes the answer, so a
    file that was never finished is worse than no file: `authorize` hands it
    to every later upload of that digest as ``{"exists": 1}``, and the client
    records the attachment as synced for good. Reported as issue #11.
    """

    def test_a_write_that_fails_part_way_leaves_nothing_behind(
        self, store: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        half_writes(monkeypatch)

        with pytest.raises(OSError, match="No space left"):
            storage.store_file(store, MD5, CONTENT)

        assert not file_path(store, MD5).exists()
        # Including the half that was written: a name nothing sweeps would
        # trade a torn file for a leak.
        assert list(file_path(store, MD5).parent.iterdir()) == []

    def test_a_write_that_cannot_be_synced_leaves_nothing_behind(
        self, store: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # A network or FUSE mount reports a lost write at sync rather than at
        # write, which is the deployment the report came from.
        monkeypatch.setattr(storage.os, "fsync", refuse)

        with pytest.raises(OSError, match="Input/output error"):
            storage.store_file(store, MD5, CONTENT)

        assert list(file_path(store, MD5).parent.iterdir()) == []

    def test_a_move_that_is_refused_leaves_the_file_that_was_there(
        self, store: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Several object-store mounts refuse to rename over an existing file.
        # Copying instead would be the torn write this is here to prevent.
        storage.store_file(store, MD5, CONTENT)
        monkeypatch.setattr(storage.os, "replace", refuse)

        with pytest.raises(OSError, match="Input/output error"):
            storage.store_file(store, MD5, b"other bytes")

        assert file_path(store, MD5).read_bytes() == CONTENT
        assert len(list(file_path(store, MD5).parent.iterdir())) == 1

    def test_a_stored_file_can_be_read_from_outside_the_server(self, store: Path) -> None:
        # `mkstemp` creates 0600 and the store has always held 0644, which a
        # backup running as somebody else depends on.
        storage.store_file(store, MD5, CONTENT)

        assert file_path(store, MD5).stat().st_mode & 0o777 == 0o644

    async def test_two_writers_of_one_digest_leave_one_whole_file(self, store: Path) -> None:
        """Each writes under a name of its own, so neither can see the other's.

        Two clients zipping one snapshot send different archives under the
        same digest, so this is not hypothetical: a shared staging name would
        let one of them move a file the other was still writing.
        """
        first = b"a" * (1024 * 1024)
        second = b"b" * len(first)

        await asyncio.gather(
            *(
                asyncio.to_thread(storage.store_file, store, MD5, body)
                for body in (first, second) * 4
            )
        )

        assert file_path(store, MD5).read_bytes() in (first, second)
        assert len(list(file_path(store, MD5).parent.iterdir())) == 1

    def test_a_read_in_flight_survives_the_file_being_replaced(self, store: Path) -> None:
        # `os.replace` unlinks the name, not the bytes: a download already
        # under way reads the file it opened to the end.
        storage.store_file(store, MD5, CONTENT)

        with file_path(store, MD5).open("rb") as reading:
            storage.store_file(store, MD5, b"other bytes")

            assert reading.read() == CONTENT


async def send(client: httpx2.AsyncClient, key: str, content: bytes = CONTENT) -> str:
    """Authorize an upload and send the bytes. Returns the key to register with."""
    authorized = (
        await client.post(
            f"/users/1/items/{key}/file",
            headers=AUTH | {"If-None-Match": "*"},
            data=authorization(),
        )
    ).json()
    await client.post(authorized["url"], content=content)
    return str(authorized["uploadKey"])


async def finish(client: httpx2.AsyncClient, key: str, upload_key: str) -> httpx2.Response:
    """Take the third step of an upload."""
    return await client.post(
        f"/users/1/items/{key}/file",
        headers=AUTH | {"If-None-Match": "*"},
        data={"upload": upload_key},
    )


class TestRegistrationChecksTheStoredFile:
    """The bytes are read back before the attachment is said to have them.

    The upload arrives whole or not at all, but a store can still take a write
    and lose it -- which is what a network or FUSE mount does -- and this is
    the last moment anything can be checked: a snapshot is stored under the
    digest of the file inside its archive, and the archive's own digest goes
    when the upload row does.
    """

    async def test_a_truncated_stored_file_is_refused(
        self, client: httpx2.AsyncClient, attachment: str, settings: Settings
    ) -> None:
        upload_key = await send(client, attachment)
        file_path(Path(settings.storage_path), MD5).write_bytes(CONTENT[:10])

        assert (await finish(client, attachment, upload_key)).status_code == 400

    async def test_bytes_that_changed_under_the_store_are_refused(
        self, client: httpx2.AsyncClient, attachment: str, settings: Settings
    ) -> None:
        # Same length, so only reading them back catches it.
        upload_key = await send(client, attachment)
        file_path(Path(settings.storage_path), MD5).write_bytes(b"?" * len(CONTENT))

        assert (await finish(client, attachment, upload_key)).status_code == 400

    async def test_a_file_that_went_away_is_refused(
        self, client: httpx2.AsyncClient, attachment: str, settings: Settings
    ) -> None:
        upload_key = await send(client, attachment)
        file_path(Path(settings.storage_path), MD5).unlink()

        assert (await finish(client, attachment, upload_key)).status_code == 400

    async def test_a_refused_file_is_removed_so_it_can_be_sent_again(
        self, client: httpx2.AsyncClient, attachment: str, settings: Settings
    ) -> None:
        """Which is the whole point of refusing.

        Left where it is, the next upload of those bytes is answered
        ``{"exists": 1}`` and the damage spreads to another attachment.
        Removed, the item claims a digest nothing backs -- a state the client
        can mend by sending the file again.
        """
        upload_key = await send(client, attachment)
        path = file_path(Path(settings.storage_path), MD5)
        path.write_bytes(CONTENT[:10])
        await finish(client, attachment, upload_key)

        assert not path.exists()

        await upload(client, attachment)
        assert (
            await client.get(
                f"/users/1/items/{attachment}/file", headers=AUTH, follow_redirects=True
            )
        ).content == CONTENT

    async def test_a_refused_registration_attaches_nothing(
        self, client: httpx2.AsyncClient, attachment: str, settings: Settings
    ) -> None:
        upload_key = await send(client, attachment)
        file_path(Path(settings.storage_path), MD5).write_bytes(CONTENT[:10])
        await finish(client, attachment, upload_key)

        item = await client.get(f"/users/1/items/{attachment}", headers=AUTH)
        assert "md5" not in item.json()["data"]
        # And the library version the failed write took is given back.
        listing = await client.get("/users/1/items?limit=1", headers=AUTH)
        assert listing.headers["Last-Modified-Version"] == "10"


PAGE = b"<!doctype html><title>Saved</title><link rel=stylesheet href=style.css>"


def snapshot_zip() -> bytes:
    """A snapshot as the desktop zips it: the page beside what it uses."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr("page.html", PAGE)
        bundle.writestr("style.css", b"body { color: teal }")
    return buffer.getvalue()


async def upload_snapshot(client: httpx2.AsyncClient, key: str, archive: bytes) -> None:
    """Run the three-step upload of a zipped snapshot."""
    authorized = (
        await client.post(
            f"/users/1/items/{key}/file",
            headers=AUTH | {"If-None-Match": "*"},
            data={
                "md5": hashlib.md5(PAGE, usedforsecurity=False).hexdigest(),
                "filename": "page.html",
                "filesize": str(len(archive)),
                "mtime": "1700000000000",
                "contentType": "text/html",
                "charset": "utf-8",
                "zipMD5": hashlib.md5(archive, usedforsecurity=False).hexdigest(),
                "zipFilename": f"{key}.zip",
            },
        )
    ).json()
    assert (await client.post(authorized["url"], content=archive)).status_code == 201
    registered = await client.post(
        f"/users/1/items/{key}/file",
        headers=AUTH | {"If-None-Match": "*"},
        data={"upload": authorized["uploadKey"]},
    )
    assert registered.status_code == 204


class TestASnapshotIsServedAsWhatItIs:
    """Stored as the ZIP its client uploaded, which is not the page."""

    async def test_viewing_it_shows_the_page_out_of_the_archive(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        await upload_snapshot(client, attachment, snapshot_zip())

        response = await client.get(f"/users/1/items/{attachment}/file/view", headers=AUTH)

        assert response.status_code == 200
        assert response.content == PAGE
        assert response.headers["content-type"].startswith("text/html")
        assert "sandbox" in response.headers["content-security-policy"]

    async def test_downloading_it_hands_over_the_archive(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        archive = snapshot_zip()
        await upload_snapshot(client, attachment, archive)

        response = await client.get(
            f"/users/1/items/{attachment}/file", headers=AUTH, follow_redirects=True
        )

        assert response.content == archive
        assert response.headers["content-type"] == "application/zip"

    async def test_an_archive_without_the_page_has_nothing_to_show(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as bundle:
            bundle.writestr("other.html", b"<p>not the one</p>")
        await upload_snapshot(client, attachment, buffer.getvalue())

        response = await client.get(f"/users/1/items/{attachment}/file/view", headers=AUTH)

        assert response.status_code == 404

    async def test_a_file_that_is_no_archive_has_nothing_to_show(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        # Registered with a `zipMD5`, which says nothing about what the bytes are.
        await upload_snapshot(client, attachment, PAGE)

        response = await client.get(f"/users/1/items/{attachment}/file/view", headers=AUTH)

        assert response.status_code == 404

    async def test_a_page_that_cannot_be_read_out_has_nothing_to_show(
        self, client: httpx2.AsyncClient, attachment: str
    ) -> None:
        archive = bytearray(snapshot_zip())
        # Mark every entry encrypted, in its local header and in the directory,
        # which is what zipfile refuses to read without a password.
        for signature, offset in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
            start = archive.find(signature)
            while start >= 0:
                archive[start + offset] |= 1
                start = archive.find(signature, start + 1)
        await upload_snapshot(client, attachment, bytes(archive))

        response = await client.get(f"/users/1/items/{attachment}/file/view", headers=AUTH)

        assert response.status_code == 404

    async def test_an_archive_listing_too_much_is_not_read_for_its_page(
        self, client: httpx2.AsyncClient, attachment: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """zipfile reads an archive's whole directory, an object per entry, to
        find one: a snapshot of a million empty entries took 21 seconds and a
        gigabyte to view, anonymously where it was shared, on every view."""
        monkeypatch.setattr(fileserving, "DIRECTORY_BYTES", 4096, raising=False)
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as bundle:
            bundle.writestr("page.html", PAGE)
            for number in range(200):
                bundle.writestr(f"empty/{number}", b"")
        await upload_snapshot(client, attachment, buffer.getvalue())

        response = await client.get(f"/users/1/items/{attachment}/file/view", headers=AUTH)

        assert response.status_code == 404
