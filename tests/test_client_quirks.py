"""Behaviours the real Zotero client needs, found by running it.

Each of these was a live failure: a 500 or a stalled upload with a green test
suite. They are collected here because they share a cause — the client does
things the published documentation does not mention.
"""

import asyncio
import contextlib
import gzip
import hashlib
import io
import json
import os
import time
import zipfile
import zlib
from pathlib import Path
from typing import Any

import httpx2
import pytest
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.responses import PlainTextResponse
from starlette.types import Receive, Scope, Send

from altero.api import bodylimit, compression
from altero.models import Library, LibraryType
from altero.services.auth import get_library
from altero.services.storage import file_path
from altero.settings import Settings
from tests.factories import make_api_key, make_group, make_item, make_user

KEY = "P9NiFoyLeZu2bZNvvuQPDWsd"
AUTH = {"Zotero-API-Key": KEY}
JSON = {"Content-Type": "application/json"}


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.sqlite'}",
        storage_path=tmp_path / "storage",
    )


@pytest.fixture
async def library(session: AsyncSession) -> Library:
    await make_user(session, user_id=1)
    # The client's own key reaches groups, which is what makes the group sync
    # in `TestGroupVersions` the one the client actually performs.
    await make_api_key(session, key=KEY, user_id=1, all_groups_read=True, all_groups_write=True)
    library = await get_library(session, LibraryType.USER, 1)
    library.version = 10
    await session.commit()
    return library


class TestGzippedRequests:
    """The client compresses full-text uploads.

    It sends `Content-Encoding: gzip` with a gzipped body. Reading that as UTF-8
    fails on the second byte of the gzip magic number, so every upload answered
    500 and the client retried forever with a growing backoff.
    """

    async def test_unrelated_headers_can_contain_opaque_bytes(
        self, client: httpx2.AsyncClient
    ) -> None:
        response = await client.get("/web/config", headers=[(b"x-label", b"caf\xe9")])
        assert response.status_code == 200

    async def test_a_gzipped_body_is_accepted(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345", item_type="attachment")
        body = json.dumps([{"key": "AAAA2345", "content": "Some text"}]).encode()

        response = await client.post(
            "/users/1/fulltext",
            headers=AUTH
            | {
                "Content-Type": "application/json",
                "Content-Encoding": "gzip",
                "If-Unmodified-Since-Version": "10",
            },
            content=gzip.compress(body),
        )

        assert response.status_code == 200
        assert response.json()["failed"] == {}

    async def test_the_content_survives_compression(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        # Non-ASCII is where a mishandled encoding shows up first.
        await make_item(session, library, key="AAAA2345", item_type="attachment")
        text = "Sicherheitslücken: zügiges Update — größer"
        body = json.dumps([{"key": "AAAA2345", "content": text}]).encode()

        await client.post(
            "/users/1/fulltext",
            headers=AUTH
            | {
                "Content-Type": "application/json",
                "Content-Encoding": "gzip",
                "If-Unmodified-Since-Version": "10",
            },
            content=gzip.compress(body),
        )

        stored = (await client.get("/users/1/items/AAAA2345/fulltext", headers=AUTH)).json()
        assert stored["content"] == text

    async def test_an_uncompressed_body_still_works(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345", item_type="attachment")

        response = await client.post(
            "/users/1/fulltext",
            headers=AUTH | {"If-Unmodified-Since-Version": "10"},
            json=[{"key": "AAAA2345", "content": "plain"}],
        )

        assert response.status_code == 200

    async def test_a_corrupt_gzip_body_is_a_400(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        # Better than a 500 with a traceback in it.
        await make_item(session, library, key="AAAA2345", item_type="attachment")

        response = await client.post(
            "/users/1/fulltext",
            headers=AUTH | JSON | {"Content-Encoding": "gzip", "If-Unmodified-Since-Version": "10"},
            content=b"not actually gzipped",
        )

        assert response.status_code == 400

    async def test_a_truncated_gzip_body_is_a_400(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345", item_type="attachment")
        body = json.dumps([{"key": "AAAA2345", "content": "Some text"}]).encode()

        response = await client.post(
            "/users/1/fulltext",
            headers=AUTH | JSON | {"Content-Encoding": "gzip", "If-Unmodified-Since-Version": "10"},
            content=gzip.compress(body)[:-12],
        )

        assert response.status_code == 400

    async def test_a_deflated_body_is_accepted(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345", item_type="attachment")
        body = json.dumps([{"key": "AAAA2345", "content": "Some text"}]).encode()

        response = await client.post(
            "/users/1/fulltext",
            headers=AUTH
            | JSON
            | {"Content-Encoding": "deflate", "If-Unmodified-Since-Version": "10"},
            content=zlib.compress(body),
        )

        assert response.status_code == 200
        assert response.json()["failed"] == {}

    async def test_a_gzip_body_of_several_members_is_read_whole(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """Concatenated members are one gzip stream, as RFC 1952 has it."""
        await make_item(session, library, key="AAAA2345", item_type="attachment")
        body = json.dumps([{"key": "AAAA2345", "content": "Some text"}]).encode()

        response = await client.post(
            "/users/1/fulltext",
            headers=AUTH | JSON | {"Content-Encoding": "gzip", "If-Unmodified-Since-Version": "10"},
            content=gzip.compress(body[:10]) + gzip.compress(body[10:]),
        )

        assert response.status_code == 200
        assert response.json()["failed"] == {}


class TestTheDecompressor:
    """How a compressed body is read, apart from any request."""

    def test_a_member_longer_than_one_read_comes_out_whole(self) -> None:
        body = os.urandom(300_000)

        assert compression._decompress(gzip.compress(body), "gzip", 10**7) == body

    def test_a_member_inflating_to_many_pieces_comes_out_whole(self) -> None:
        body = b"\0" * (5 * 1024 * 1024) + b"end"

        assert compression._decompress(gzip.compress(body), "gzip", 10**7) == body

    @pytest.mark.parametrize(
        "compressed", [gzip.compress(b"x" * 5000), gzip.compress(b"x" * 500)[:-4]]
    )
    def test_a_refused_body_gives_back_what_it_took(self, compressed: bytes) -> None:
        budget = compression._Budget()

        with contextlib.suppress(compression._TooLarge):
            assert compression._decompress(compressed, "gzip", 1000, budget) is None

        assert budget.used == 0

    def test_padding_between_members_is_skipped(self) -> None:
        compressed = gzip.compress(b"one ") + b"\0" * 1_000_000 + gzip.compress(b"two")

        assert compression._decompress(compressed, "gzip", 10**7) == b"one two"

    def test_members_are_read_up_to_the_limit(self) -> None:
        member = gzip.compress(b"x")

        assert compression._decompress(member * compression.MAX_MEMBERS, "gzip", 10**7) == (
            b"x" * compression.MAX_MEMBERS
        )
        too_many = member * (compression.MAX_MEMBERS + 1)
        assert compression._decompress(too_many, "gzip", 10**7) is None

    def test_a_body_of_empty_members_is_refused_without_reading_it_all(self) -> None:
        """Each member once copied the rest of the body: two megabytes of empty
        members took seconds, and the allowed 128 MB hours, before a key."""
        body = gzip.compress(b"") * 100_000
        started = time.monotonic()

        assert compression._decompress(body, "gzip", compression.MAX_BODY_BYTES) is None
        assert time.monotonic() - started < 1


class TestCompressedBodyLimits:
    """A compressed body is read and inflated before anybody is authenticated.

    So it is bounded both ways: a body larger than the limit is refused before
    it is all read, and one that inflates past the limit is refused before it is
    all inflated. A few hundred kilobytes of gzip otherwise became gigabytes in
    memory, at the request of anybody able to reach the port.
    """

    @pytest.fixture(autouse=True)
    def small_limit(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(compression, "MAX_BODY_BYTES", 1000)

    async def test_a_body_inflating_past_the_limit_is_refused(
        self, client: httpx2.AsyncClient
    ) -> None:
        response = await client.post(
            "/users/1/fulltext",
            headers={"Content-Encoding": "gzip"},
            content=gzip.compress(b"[" + b" " * 100_000 + b"]"),
        )

        assert response.status_code == 413

    async def test_a_compressed_body_past_the_limit_is_refused_unread(
        self, client: httpx2.AsyncClient
    ) -> None:
        response = await client.post(
            "/users/1/fulltext",
            headers={"Content-Encoding": "gzip"},
            content=bytes(range(256)) * 20,
        )

        assert response.status_code == 413

    @pytest.mark.parametrize(
        ("path", "limit"),
        [("/oauth/token", bodylimit.OAUTH_BYTES), ("/web/auth/login", bodylimit.PUBLIC_BYTES)],
    )
    async def test_a_body_is_held_to_its_route_s_limit_once_inflated(
        self,
        client: httpx2.AsyncClient,
        monkeypatch: pytest.MonkeyPatch,
        path: str,
        limit: int,
    ) -> None:
        # The route's own limit counts what arrives, which for a compressed body
        # is the gzip; inflated, it was held only to the API's 128 MiB.
        monkeypatch.setattr(compression, "MAX_BODY_BYTES", bodylimit.API_BYTES)
        inflated = b"[" + b" " * limit + b"]"
        response = await client.post(
            path,
            headers={"Content-Encoding": "gzip", "Content-Type": "application/json"},
            content=gzip.compress(inflated),
        )

        assert response.status_code == 413
        assert response.text == f"Request body is larger than {limit} bytes"

    async def test_an_upload_is_never_compressed(self, client: httpx2.AsyncClient) -> None:
        # Inflating means holding the whole body in memory, which an upload of
        # up to the upload limit must never be. No client compresses one.
        response = await client.post(
            "/storage/upload/whatever",
            headers={"Content-Encoding": "gzip"},
            content=gzip.compress(b"bytes"),
        )

        assert response.status_code == 415

    async def test_a_body_inside_the_limit_is_untouched(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345", item_type="attachment")
        body = json.dumps([{"key": "AAAA2345", "content": "x" * 800}]).encode()

        response = await client.post(
            "/users/1/fulltext",
            headers=AUTH | JSON | {"Content-Encoding": "gzip", "If-Unmodified-Since-Version": "10"},
            content=gzip.compress(body),
        )

        assert response.status_code == 200


class TestInflatedBodiesTogether:
    """Each compressed body is held to its route's limit, before anybody is
    authenticated; forty of them at once were ten gigabytes. So what they
    inflate to is held to one budget for the whole process, for as long as the
    application has them, and a body past what is left is asked to come back."""

    async def test_a_body_past_what_is_left_is_asked_to_come_back(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(compression, "MAX_INFLATED_BYTES", 1500, raising=False)
        entered = asyncio.Event()
        release = asyncio.Event()

        async def application(scope: Scope, receive: Receive, send: Send) -> None:
            message = await receive()
            entered.set()
            await release.wait()
            await PlainTextResponse(str(len(message["body"])))(scope, receive, send)

        middleware = compression.DecompressionMiddleware(application, upload_bytes=0)
        transport = httpx2.ASGITransport(app=middleware)
        async with httpx2.AsyncClient(transport=transport, base_url="http://testserver") as client:

            def post() -> Any:
                body = gzip.compress(b" " * 1000)
                return client.post(
                    "/users/1/items", headers={"Content-Encoding": "gzip"}, content=body
                )

            first = asyncio.create_task(post())
            await entered.wait()

            # Bounded, so that a second body let through fails rather than hangs.
            second = await asyncio.wait_for(post(), 5)

            assert second.status_code == 503
            assert second.headers["Retry-After"].isdigit()
            release.set()
            assert (await first).text == "1000"
            # Given back once the application is done with it.
            assert (await post()).text == "1000"
            assert compression._inflated.used == 0


class TestUploadUrl:
    async def test_the_upload_url_is_absolute(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        # The client passes this straight to XMLHttpRequest.open(), which
        # rejects a bare path with "is not a valid URL".
        await make_item(session, library, key="AAAA2345", item_type="attachment")

        body = (
            await client.post(
                "/users/1/items/AAAA2345/file",
                headers=AUTH | {"If-None-Match": "*"},
                data={
                    "md5": "0" * 32,
                    "filename": "f.txt",
                    "filesize": "5",
                    "mtime": "1700000000000",
                },
            )
        ).json()

        assert body["url"].startswith("http://")
        assert body["url"].endswith(f"/storage/upload/{body['uploadKey']}")


class TestZippedUploads:
    """A snapshot is uploaded as a ZIP.

    `md5` is then the digest of the *original* file, while the bytes on the wire
    are the ZIP and `filesize` is the ZIP's size. Checking the transfer against
    `md5` therefore rejects every snapshot the connector saves.
    """

    CONTENT = b"<html>a snapshot</html>"
    ZIPPED = b"PK\x03\x04 pretend this is a zip"

    def original_md5(self) -> str:
        """The digest the item claims: the file inside the archive."""
        return hashlib.md5(self.CONTENT, usedforsecurity=False).hexdigest()

    def zip_md5(self) -> str:
        """The archive's own digest, which it is stored under."""
        return hashlib.md5(self.ZIPPED, usedforsecurity=False).hexdigest()

    async def test_a_zip_digest_that_is_not_hexadecimal_is_refused(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """Thirty-two characters of anything were authorized, for an archive
        that could then never be stored under that name."""
        await make_item(session, library, key="AAAA2345", item_type="attachment")

        response = await client.post(
            "/users/1/items/AAAA2345/file",
            headers=AUTH | {"If-None-Match": "*"},
            data={
                "md5": self.original_md5(),
                "filename": "page.html",
                "filesize": str(len(self.ZIPPED)),
                "mtime": "1700000000000",
                "zipMD5": "z" * 32,
                "zipFilename": "AAAA2345.zip",
            },
        )

        assert response.status_code == 400
        assert "zipMD5" in response.text

    async def test_a_zipped_upload_is_validated_against_the_zip_digest(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345", item_type="attachment")
        original_md5 = hashlib.md5(self.CONTENT, usedforsecurity=False).hexdigest()
        zip_md5 = hashlib.md5(self.ZIPPED, usedforsecurity=False).hexdigest()

        authorized = (
            await client.post(
                "/users/1/items/AAAA2345/file",
                headers=AUTH | {"If-None-Match": "*"},
                data={
                    "md5": original_md5,
                    "filename": "page.html",
                    "filesize": str(len(self.ZIPPED)),
                    "mtime": "1700000000000",
                    "zipMD5": zip_md5,
                    "zipFilename": "AAAA2345.zip",
                },
            )
        ).json()

        upload = await client.post(authorized["url"], content=self.ZIPPED)
        assert upload.status_code == 201

        registered = await client.post(
            "/users/1/items/AAAA2345/file",
            headers=AUTH | {"If-None-Match": "*"},
            data={"upload": authorized["uploadKey"]},
        )
        assert registered.status_code == 204

    async def test_the_item_records_the_original_digest(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        # The client sends this back as If-Match next time, so recording the
        # zip's digest instead would make every later upload fail with 412.
        await make_item(session, library, key="AAAA2345", item_type="attachment")
        original_md5 = hashlib.md5(self.CONTENT, usedforsecurity=False).hexdigest()
        zip_md5 = hashlib.md5(self.ZIPPED, usedforsecurity=False).hexdigest()

        authorized = (
            await client.post(
                "/users/1/items/AAAA2345/file",
                headers=AUTH | {"If-None-Match": "*"},
                data={
                    "md5": original_md5,
                    "filename": "page.html",
                    "filesize": str(len(self.ZIPPED)),
                    "mtime": "1700000000000",
                    "zipMD5": zip_md5,
                    "zipFilename": "AAAA2345.zip",
                },
            )
        ).json()
        await client.post(authorized["url"], content=self.ZIPPED)
        await client.post(
            "/users/1/items/AAAA2345/file",
            headers=AUTH | {"If-None-Match": "*"},
            data={"upload": authorized["uploadKey"]},
        )

        data = (await client.get("/users/1/items/AAAA2345", headers=AUTH)).json()["data"]
        assert data["md5"] == original_md5
        assert data["filename"] == "page.html"

    async def test_the_wrong_zip_digest_is_still_refused(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345", item_type="attachment")

        authorized = (
            await client.post(
                "/users/1/items/AAAA2345/file",
                headers=AUTH | {"If-None-Match": "*"},
                data={
                    "md5": "0" * 32,
                    "filename": "page.html",
                    "filesize": str(len(self.ZIPPED)),
                    "mtime": "1700000000000",
                    "zipMD5": "1" * 32,
                    "zipFilename": "AAAA2345.zip",
                },
            )
        ).json()

        response = await client.post(authorized["url"], content=self.ZIPPED)

        assert response.status_code == 400

    async def send(self, client: httpx2.AsyncClient, key: str = "AAAA2345") -> str:
        """Authorize a snapshot and send its archive. Returns the upload key."""
        authorized = (
            await client.post(
                f"/users/1/items/{key}/file",
                headers=AUTH | {"If-None-Match": "*"},
                data={
                    "md5": hashlib.md5(self.CONTENT, usedforsecurity=False).hexdigest(),
                    "filename": "page.html",
                    "filesize": str(len(self.ZIPPED)),
                    "mtime": "1700000000000",
                    "zipMD5": hashlib.md5(self.ZIPPED, usedforsecurity=False).hexdigest(),
                    "zipFilename": f"{key}.zip",
                },
            )
        ).json()
        await client.post(authorized["url"], content=self.ZIPPED)
        return str(authorized["uploadKey"])

    async def test_a_damaged_archive_is_refused_at_registration(
        self,
        client: httpx2.AsyncClient,
        session: AsyncSession,
        library: Library,
        settings: Settings,
    ) -> None:
        """And the check is against the archive, not the file inside it.

        A snapshot is stored under the archive's own digest, `zipMD5`, which is
        what its bytes are read back against; checking them against `md5`
        would refuse every snapshot ever uploaded.
        """
        await make_item(session, library, key="AAAA2345", item_type="attachment")
        upload_key = await self.send(client)
        stored = file_path(Path(settings.storage_path), self.zip_md5())
        # Same length, so only reading the bytes back catches it.
        stored.write_bytes(b"PK\x03\x04 PRETEND THIS IS A ZIP")

        response = await client.post(
            "/users/1/items/AAAA2345/file",
            headers=AUTH | {"If-None-Match": "*"},
            data={"upload": upload_key},
        )

        assert response.status_code == 400
        assert not stored.exists()

    async def test_another_clients_archive_of_the_same_page_is_its_own_file(
        self,
        client: httpx2.AsyncClient,
        session: AsyncSession,
        library: Library,
        settings: Settings,
    ) -> None:
        """Two clients zipping one snapshot make different archives, and both stay.

        They share `md5`, the file inside, and each is stored under its own
        `zipMD5`, as upstream stores them: neither can replace the other, and
        each attachment downloads the archive its own client sent.
        """
        await make_item(session, library, key="AAAA2345", item_type="attachment")
        await make_item(session, library, key="BBBB2345", item_type="attachment")
        first = self.ZIPPED
        second = io.BytesIO()
        with zipfile.ZipFile(second, "w") as archive:
            archive.writestr("page.html", self.CONTENT)

        for key, body in (("AAAA2345", first), ("BBBB2345", second.getvalue())):
            self.ZIPPED = body
            upload_key = await self.send(client, key)
            registered = await client.post(
                f"/users/1/items/{key}/file",
                headers=AUTH | {"If-None-Match": "*"},
                data={"upload": upload_key},
            )
            assert registered.status_code == 204

        for key, body in (("AAAA2345", first), ("BBBB2345", second.getvalue())):
            stored = file_path(Path(settings.storage_path), hashlib.md5(body).hexdigest())
            assert stored.read_bytes() == body
            served = await client.get(f"/users/1/items/{key}/file/content", headers=AUTH)
            assert served.content == body


class TestGroupVersions:
    """The client asks for its groups by version, every sync.

    `GET /users/<id>/groups?format=versions` is the first thing
    `Sync.Runner.checkLibraries` does with groups, and it iterates the answer
    with `for (groupID in ...)`. Answering with the JSON array the default
    format returns hands it array indices instead of group ids: with one group
    it read `0`, called `getGroup(0)`, and the sync died on "Group ID not
    provided" before any library was synced. An empty library hid it -- an
    empty array iterates to nothing.
    """

    @pytest.fixture
    async def group(self, session: AsyncSession, library: Library) -> Library:
        group = await make_group(session, group_id=42, owner_id=1, name="Kollaps")
        group.version = 7
        await session.commit()
        return group

    async def test_the_versions_format_is_keyed_by_group_id(
        self, client: httpx2.AsyncClient, group: Library
    ) -> None:
        response = await client.get("/users/1/groups?format=versions", headers=AUTH)

        assert response.status_code == 200
        assert response.json() == {"42": 7}

    async def test_a_user_with_no_groups_answers_an_empty_object(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        response = await client.get("/users/1/groups?format=versions", headers=AUTH)

        assert response.json() == {}

    async def test_the_version_is_the_one_the_group_itself_reports(
        self, client: httpx2.AsyncClient, group: Library
    ) -> None:
        # The client compares the two to decide whether to re-download the
        # group, so a mismatch is either a download every sync or none ever.
        versions = (await client.get("/users/1/groups?format=versions", headers=AUTH)).json()
        rendered = (await client.get("/groups/42", headers=AUTH)).json()

        assert versions["42"] == rendered["version"]

    async def test_the_default_format_is_still_the_group_listing(
        self, client: httpx2.AsyncClient, group: Library
    ) -> None:
        response = await client.get("/users/1/groups", headers=AUTH)

        assert [rendered["id"] for rendered in response.json()] == [42]


class TestFileDownloads:
    """The client reads a download's metadata off a redirect, and only there.

    `zfs.js` asks for the file with `followRedirects: false` and populates
    `requestData` from `Zotero-File-Modification-Time`, `Zotero-File-MD5` and
    `Zotero-File-Compressed` on the 302. Answering the download with the bytes
    and a 200 means it reads none of them, so `processDownload` is reached with
    nothing set and throws "'data.mtime' not set" -- which is a file sync error
    for every attachment in the library, on every sync.

    It then makes a *second, fresh* request for the location: `HTTP.download`
    is passed no `headers`, because upstream's location is a presigned S3 URL
    and carries its own permission. So altero's has to carry one too, and the
    tests below fetch it the way the client does -- with nothing attached.
    """

    CONTENT = b"%PDF-1.4 a paper"
    ZIPPED = b"PK\x03\x04 pretend this is a zip"

    async def _upload(
        self,
        client: httpx2.AsyncClient,
        key: str,
        body: bytes,
        *,
        filename: str = "paper.pdf",
        zipped: bool = False,
    ) -> str:
        """Upload ``body`` for item ``key``, returning the recorded digest."""
        digest = hashlib.md5(self.CONTENT if zipped else body, usedforsecurity=False).hexdigest()
        form = {
            "md5": digest,
            "filename": filename,
            "filesize": str(len(body)),
            "mtime": "1700000000000",
        }
        if zipped:
            form |= {
                "zipMD5": hashlib.md5(body, usedforsecurity=False).hexdigest(),
                "zipFilename": f"{key}.zip",
            }

        authorized = (
            await client.post(
                f"/users/1/items/{key}/file",
                headers=AUTH | {"If-None-Match": "*"},
                data=form,
            )
        ).json()
        await client.post(authorized["url"], content=body)
        await client.post(
            f"/users/1/items/{key}/file",
            headers=AUTH | {"If-None-Match": "*"},
            data={"upload": authorized["uploadKey"]},
        )
        return digest

    async def test_the_download_redirects_and_carries_the_file_headers(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345", item_type="attachment")
        digest = await self._upload(client, "AAAA2345", self.CONTENT)

        response = await client.get("/users/1/items/AAAA2345/file", headers=AUTH)

        assert response.status_code == 302
        assert response.headers["Zotero-File-Modification-Time"] == "1700000000000"
        assert response.headers["Zotero-File-MD5"] == digest
        assert response.headers["Zotero-File-Compressed"] == "No"
        assert response.headers["Location"]

    async def test_the_redirect_leads_to_the_bytes_without_the_key(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        # Not `follow_redirects=True` with the headers still attached: httpx2
        # would resend them and this would pass against a location only an API
        # key can open, which is the location altero used to send.
        await make_item(session, library, key="AAAA2345", item_type="attachment")
        await self._upload(client, "AAAA2345", self.CONTENT)

        redirect = await client.get("/users/1/items/AAAA2345/file", headers=AUTH)
        response = await client.get(redirect.headers["Location"])

        assert response.status_code == 200
        assert response.content == self.CONTENT

    async def test_a_zipped_upload_is_announced_as_compressed(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        # The stored bytes are the archive; the item's `md5` describes the file
        # inside it. Saying `No` here would have the client write the ZIP itself
        # to disk under the attachment's name.
        await make_item(session, library, key="AAAA2345", item_type="attachment")
        await self._upload(client, "AAAA2345", self.ZIPPED, filename="page.html", zipped=True)

        response = await client.get("/users/1/items/AAAA2345/file", headers=AUTH)

        assert response.headers["Zotero-File-Compressed"] == "Yes"

    async def test_it_names_the_file_inside_the_archive(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        """What the attachment says it is, which is what the client keeps as synced."""
        await make_item(session, library, key="AAAA2345", item_type="attachment")
        digest = await self._upload(
            client, "AAAA2345", self.ZIPPED, filename="page.html", zipped=True
        )

        response = await client.get("/users/1/items/AAAA2345/file", headers=AUTH)

        assert response.headers["Zotero-File-MD5"] == digest

    async def test_telling_a_wrapper_apart_reads_nothing(
        self,
        client: httpx2.AsyncClient,
        session: AsyncSession,
        library: Library,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Recorded when the archive was registered, so no download hashes it."""
        from altero.services import storage

        await make_item(session, library, key="AAAA2345", item_type="attachment")
        await self._upload(client, "AAAA2345", self.ZIPPED, filename="page.html", zipped=True)
        hashed: list[object] = []
        digest_of = storage._digest_of

        def recording(*args: Any) -> str:
            hashed.append(args)
            return digest_of(*args)

        monkeypatch.setattr(storage, "_digest_of", recording)
        redirect = await client.get("/users/1/items/AAAA2345/file", headers=AUTH)
        served = await client.get(redirect.headers["Location"])

        assert served.content == self.ZIPPED
        assert hashed == []

    async def test_an_attachment_that_is_itself_a_zip_is_not_compressed(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        # A .docx or .epub is a ZIP too. What distinguishes the wrapper is that
        # it was uploaded as one, with a `zipMD5`.
        await make_item(session, library, key="AAAA2345", item_type="attachment")
        await self._upload(client, "AAAA2345", self.ZIPPED, filename="thesis.docx")

        response = await client.get("/users/1/items/AAAA2345/file", headers=AUTH)

        assert response.headers["Zotero-File-Compressed"] == "No"

    async def test_a_missing_file_is_still_a_404(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        # The client treats 404 as "nothing to download" and marks the
        # attachment in sync, so it must not become a redirect to nowhere.
        await make_item(session, library, key="AAAA2345", item_type="attachment")

        response = await client.get("/users/1/items/AAAA2345/file", headers=AUTH)

        assert response.status_code == 404


#: An attachment's fields in an order no client would send them in, which is
#: what a field table with no order of its own can hand back.
SCRAMBLED = {
    "url": "https://example.invalid/paper.pdf",
    "contentType": "application/pdf",
    "filename": "paper.pdf",
    "linkMode": "imported_url",
    "title": "Volltext",
}


class TestAttachmentFieldOrder:
    """`linkMode` has to be emitted before `filename`.

    `Zotero.Item.fromJSON` walks the object with `for (let field in json)` and
    sets the attachment path when it reaches `filename`, which throws "Link mode
    must be set before setting attachment path" if `linkMode` has not been seen
    yet. The item is then queued in `syncQueue` and retried forever.

    Field rows carry no order of their own, so the order they were written in is
    whatever the database hands back -- insertion order under SQLite, nothing in
    particular under PostgreSQL.
    """

    async def test_link_mode_precedes_filename(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345", item_type="attachment", fields=SCRAMBLED)

        data = (await client.get("/users/1/items/AAAA2345", headers=AUTH)).json()["data"]
        keys = list(data)

        assert keys.index("linkMode") < keys.index("filename")

    async def test_the_order_is_the_one_upstream_emits(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        # Read off an imported_url attachment as zotero.org serves it.
        await make_item(
            session,
            library,
            key="AAAA2345",
            item_type="attachment",
            fields=SCRAMBLED
            | {"charset": "utf-8", "md5": "0" * 32, "mtime": "1700000000000", "note": ""},
        )

        data = (await client.get("/users/1/items/AAAA2345", headers=AUTH)).json()["data"]
        emitted = [
            key for key in data if key in SCRAMBLED or key in {"charset", "md5", "mtime", "note"}
        ]

        assert emitted == [
            "linkMode",
            "title",
            "url",
            "contentType",
            "charset",
            "filename",
            "md5",
            "mtime",
            "note",
        ]

    async def test_a_normal_item_follows_the_schema(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(
            session,
            library,
            key="BBBB2345",
            item_type="journalArticle",
            fields={"date": "2020", "title": "A paper", "DOI": "10.0/x"},
        )

        data = (await client.get("/users/1/items/BBBB2345", headers=AUTH)).json()["data"]
        emitted = [key for key in data if key in {"title", "date", "DOI"}]

        assert emitted == ["title", "date", "DOI"]


class TestAttachmentModificationTime:
    """`mtime` is a number in the item JSON, where every field beside it is text.

    api.zotero.org serves `"mtime": 1299848186000` -- read off an attachment in
    public group 91 -- with `md5` next to it as a string. `Item.fromJSON`
    ignores both, so an ordinary sync never notices the difference, but
    `Zotero.Sync.Storage.Local.resolveConflicts` assigns `conflict.right.mtime`
    straight from the cached remote JSON when a file conflict is settled in
    favour of the local copy, and the `attachmentSyncedModificationTime` setter
    throws "must be a number" on anything else. A file conflict is exactly what
    two clients syncing one library produce.
    """

    async def test_it_is_served_as_a_number(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(
            session,
            library,
            key="AAAA2345",
            item_type="attachment",
            fields=SCRAMBLED | {"md5": "0" * 32, "mtime": "1785701798544"},
        )

        data = (await client.get("/users/1/items/AAAA2345", headers=AUTH)).json()["data"]

        assert data["mtime"] == 1785701798544
        assert not isinstance(data["mtime"], str)

    async def test_the_digest_beside_it_stays_text(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        # `md5` is a hex digest, which happens to be all digits often enough
        # that coercing by shape rather than by name would eventually turn one
        # into a number.
        await make_item(
            session,
            library,
            key="AAAA2345",
            item_type="attachment",
            fields=SCRAMBLED | {"md5": "1" * 32, "mtime": "1785701798544"},
        )

        data = (await client.get("/users/1/items/AAAA2345", headers=AUTH)).json()["data"]

        assert data["md5"] == "1" * 32

    async def test_it_keeps_its_place_in_the_order(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        # Emitting it as a number must not move it, for the reason
        # `TestAttachmentFieldOrder` exists.
        await make_item(
            session,
            library,
            key="AAAA2345",
            item_type="attachment",
            fields=SCRAMBLED | {"md5": "0" * 32, "mtime": "1785701798544"},
        )

        data = (await client.get("/users/1/items/AAAA2345", headers=AUTH)).json()["data"]
        keys = list(data)

        assert keys.index("filename") < keys.index("md5") < keys.index("mtime")

    async def test_something_that_is_not_a_timestamp_is_left_alone(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        # Nothing stops a write storing text here, and serving it back as it
        # was stored is better than a 500 on reading the library.
        await make_item(
            session,
            library,
            key="AAAA2345",
            item_type="attachment",
            fields=SCRAMBLED | {"mtime": "whenever"},
        )

        data = (await client.get("/users/1/items/AAAA2345", headers=AUTH)).json()["data"]

        assert data["mtime"] == "whenever"


class TestAttachmentWithoutAFile:
    """A stored-file attachment with no file yet serves `md5` and `mtime` as null.

    Upstream renders item JSON with every attachment property present, so an
    `imported_file`, `imported_url` or `embedded_image` attachment carries both
    keys whether a file was registered or not (`Zotero_Item::toJSON`, called
    with `$includeEmpty`). It never stores them empty either: a write naming an
    empty `md5` or `mtime` is skipped (`Zotero_Items::updateFromJSON`).

    The Android application depends on the null. It repairs a stored digest only
    when it reads as `"null"` and drops an attachment whose `mtime` does not
    parse, so an empty string in either leaves the file never uploaded, and
    only an upload could have filled them in. Reported in issue 13.
    """

    async def test_both_are_null_before_a_file_arrives(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(session, library, key="AAAA2345", item_type="attachment", fields=SCRAMBLED)

        data = (await client.get("/users/1/items/AAAA2345", headers=AUTH)).json()["data"]

        assert data["md5"] is None
        assert data["mtime"] is None
        keys = list(data)
        assert keys.index("filename") < keys.index("md5") < keys.index("mtime")

    async def test_an_empty_value_already_stored_is_served_as_null(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        # What a library written to before this was fixed holds.
        await make_item(
            session,
            library,
            key="AAAA2345",
            item_type="attachment",
            fields=SCRAMBLED | {"md5": "", "mtime": ""},
        )

        data = (await client.get("/users/1/items/AAAA2345", headers=AUTH)).json()["data"]

        assert data["md5"] is None
        assert data["mtime"] is None

    async def test_a_linked_attachment_carries_neither(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        await make_item(
            session,
            library,
            key="AAAA2345",
            item_type="attachment",
            fields={"linkMode": "linked_url", "url": "https://example.invalid/", "title": "Link"},
        )

        data = (await client.get("/users/1/items/AAAA2345", headers=AUTH)).json()["data"]

        assert "md5" not in data
        assert "mtime" not in data

    async def test_writing_them_empty_stores_nothing(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        written = await client.post(
            "/users/1/items",
            headers=AUTH,
            json=[
                {
                    "itemType": "attachment",
                    "linkMode": "imported_file",
                    "title": "Empty",
                    "filename": "empty.pdf",
                    "md5": "",
                    "mtime": "",
                }
            ],
        )
        key = written.json()["success"]["0"]

        data = (await client.get(f"/users/1/items/{key}", headers=AUTH)).json()["data"]

        assert data["md5"] is None
        assert data["mtime"] is None

    async def test_writing_them_empty_leaves_a_registered_file_alone(
        self, client: httpx2.AsyncClient, session: AsyncSession, library: Library
    ) -> None:
        item = await make_item(
            session,
            library,
            key="AAAA2345",
            item_type="attachment",
            fields=SCRAMBLED | {"md5": "0" * 32, "mtime": "1785701798544"},
        )

        written = await client.patch(
            "/users/1/items/AAAA2345",
            headers=AUTH | {"If-Unmodified-Since-Version": str(item.version)},
            json={"md5": "", "mtime": ""},
        )
        assert written.status_code == 204

        data = (await client.get("/users/1/items/AAAA2345", headers=AUTH)).json()["data"]
        assert data["md5"] == "0" * 32
        assert data["mtime"] == 1785701798544


class TestErrorBodies:
    async def test_an_unexpected_failure_does_not_leak_a_traceback(
        self, client: httpx2.AsyncClient, library: Library
    ) -> None:
        # The client logs the whole response body, so a traceback ends up in the
        # user's debug output and in bug reports.
        response = await client.post(
            "/users/1/fulltext",
            headers=AUTH | JSON | {"Content-Encoding": "gzip", "If-Unmodified-Since-Version": "10"},
            content=b"\x1f\x8b broken",
        )

        assert response.status_code == 400
        assert "Traceback" not in response.text
        assert "altero/api" not in response.text
