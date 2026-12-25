"""The authorization server, exercised mostly by trying to break it.

The happy path is one class here and the other nine are attacks, which is the
proportion the subject deserves: an OAuth server that works is easy, and an
OAuth server that works *and refuses everything else* is the entire job. Each
class below names the thing it stops, and several of them exist because the
implementation this replaces did not stop them.
"""

import base64
import hashlib
import json
import secrets
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx2
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from altero.app import create_app
from altero.errors import InvalidInputError
from altero.models import LibraryType, TotpCredential, User, WebSession
from altero.models.oauth import (
    OAuthAuthorizationRequest,
    OAuthClient,
    OAuthCode,
    OAuthDeviceCode,
    OAuthToken,
)
from altero.services import admin, jws, oauthclients, oauthserver, passwords, webauth
from altero.services.auth import get_library
from altero.settings import Settings
from tests.factories import make_group, make_item, make_user

CSRF_HEADER = "X-CSRF-Token"
PASSWORD = "correct horse battery staple"
PUBLIC_URL = "https://library.example.org"
REDIRECT = "https://app.example.com/callback"
SIGNED_OUT = "https://app.example.com/signed-out"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """Settings with a public URL, which the authorization server requires.

    Required rather than defaulted: see :func:`altero.services.oauthserver.issuer`.
    ``TestTheIssuerIsNotTakenFromTheRequest`` below is the test that holds it.
    """
    return Settings(
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.sqlite'}",
        storage_path=tmp_path / "storage",
        public_url=PUBLIC_URL,
    )


@pytest.fixture
async def app(settings: Settings) -> AsyncIterator[FastAPI]:
    application = create_app(settings)
    await application.state.database.create_all()
    yield application
    await application.state.database.dispose()


def pkce() -> tuple[str, str]:
    """Return a verifier and its S256 challenge."""
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        .decode("ascii")
        .rstrip("=")
    )
    return verifier, challenge


async def make_client(
    session: AsyncSession,
    *,
    client_id: str = "notebook",
    redirect_uris: list[str] | None = None,
    scopes: str = "openid profile email groups library.read library.write files.read notes.read",
    confidential: bool = False,
    post_logout_redirect_uris: list[str] | None = None,
    device_grant: bool = True,
) -> tuple[OAuthClient, str | None]:
    return await oauthclients.create(
        session,
        client_id=client_id,
        name="Notebook",
        redirect_uris=redirect_uris or [REDIRECT],
        scopes=scopes,
        description="Reads your library into a notebook",
        confidential=confidential,
        post_logout_redirect_uris=(
            [SIGNED_OUT] if post_logout_redirect_uris is None else post_logout_redirect_uris
        ),
        device_grant=device_grant,
    )


async def make_account(client: httpx2.AsyncClient, username: str = "ada") -> int:
    """Register an account through the interface and leave the browser signed in."""
    response = await client.post(
        "/web/auth/register",
        json={
            "username": username,
            "password": PASSWORD,
            "email": f"{username}@example.org",
            "displayName": "Ada Lovelace",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["user"]["id"]


def csrf(client: httpx2.AsyncClient) -> dict[str, str]:
    return {CSRF_HEADER: client.cookies.get("altero_csrf") or ""}


async def authorize(
    client: httpx2.AsyncClient,
    *,
    challenge: str,
    client_id: str = "notebook",
    redirect_uri: str = REDIRECT,
    scope: str = "openid library.read",
    state: str = "opaque-state",
    nonce: str = "",
    method: str = "S256",
) -> httpx2.Response:
    return await client.get(
        "/oauth/authorize",
        params={
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": scope,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": method,
            **({"nonce": nonce} if nonce else {}),
        },
        follow_redirects=False,
    )


async def grant(client: httpx2.AsyncClient, handle: str, approve: bool = True) -> str:
    """Approve a pending authorization and return where the browser is sent."""
    response = await client.post(
        f"/web/oauth/pending/{handle}",
        json={"approve": approve, "currentPassword": PASSWORD},
        headers=csrf(client),
    )
    assert response.status_code == 200, response.text
    return response.json()["redirect"]


def code_from(redirect: str) -> str:
    from urllib.parse import parse_qs, urlparse

    return parse_qs(urlparse(redirect).query)["code"][0]


@pytest.mark.parametrize("first", ["approve", "deny"])
@pytest.mark.parametrize("second", ["approve", "deny"])
async def test_an_older_device_consent_cannot_change_an_answer(
    session: AsyncSession, first: str, second: str
) -> None:
    from altero.errors import NotFoundError

    user = await admin.create_user(session, username="ada")
    await make_client(session)
    device = await oauthserver.begin_device(session, client_id="notebook", scope="library.read")
    handles = [await oauthserver.claim_user_code(session, device.user_code) for _ in range(2)]
    if first == "approve":
        await oauthserver.approve(session, handles[0], user)
    else:
        await oauthserver.deny(session, handles[0])

    if second == "approve":
        with pytest.raises(NotFoundError):
            await oauthserver.approve(session, handles[1], user)
    else:
        with pytest.raises(NotFoundError):
            await oauthserver.deny(session, handles[1])


async def full_flow(
    client: httpx2.AsyncClient,
    session: AsyncSession,
    *,
    scope: str = "openid library.read",
    nonce: str = "",
) -> dict:
    """Register a client and an account, walk the whole flow, return the tokens."""
    await make_client(session)
    await make_account(client)
    return await walk_flow(client, scope=scope, nonce=nonce)


async def walk_flow(
    client: httpx2.AsyncClient,
    *,
    scope: str = "openid library.read",
    nonce: str = "",
) -> dict:
    """Walk the flow for a client and an account that already exist."""
    verifier, challenge = pkce()

    started = await authorize(client, challenge=challenge, scope=scope, nonce=nonce)
    handle = started.headers["location"].split("request=")[1]
    redirect = await grant(client, handle)

    tokens = await client.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "client_id": "notebook",
            "code": code_from(redirect),
            "code_verifier": verifier,
            "redirect_uri": REDIRECT,
        },
    )
    assert tokens.status_code == 200, tokens.text
    return tokens.json()


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def basic(client_id: str, secret: str) -> dict[str, str]:
    """Return the header a client presenting its secret as HTTP Basic sends."""
    encoded = base64.b64encode(f"{client_id}:{secret}".encode()).decode()
    return {"Authorization": f"Basic {encoded}"}


def raw_basic(credentials: str) -> dict[str, str]:
    """Return a Basic header carrying ``credentials`` exactly as given."""
    return {"Authorization": f"Basic {base64.b64encode(credentials.encode()).decode()}"}


def claims_of(id_token: str) -> dict:
    """Return an ID token's payload without verifying it.

    Only for tests that are about *what* is claimed. That the signature holds
    is ``TestTheIdToken`` above, and it does the verification properly.
    """
    payload = id_token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))


async def make_note(session: AsyncSession, user_id: int) -> None:
    """Put a note in an account's personal library."""
    library = await get_library(session, LibraryType.USER, user_id)
    await make_item(
        session,
        library,
        key="NOTE1234",
        item_type="note",
        fields={"note": "<p>confidential</p>"},
    )


async def make_attachment(session: AsyncSession, user_id: int) -> None:
    """Put an attachment in an account's personal library."""
    library = await get_library(session, LibraryType.USER, user_id)
    await make_item(session, library, key="ATTA1234", item_type="attachment")


async def only_user(session: AsyncSession) -> User:
    """Return the one account these tests make."""
    user = await session.scalar(select(User))
    assert user is not None
    return user


# --------------------------------------------------------------------------


class TestTheRedirectUriIsMatchedAgainstTheRegistration:
    """The check that decides whether this is an authorization server or a phish.

    The code is handed to the browser. The only thing that keeps it from being
    handed to somebody else is that its destination was written down before the
    request arrived.
    """

    async def test_an_unregistered_redirect_uri_is_refused(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_client(session)
        _, challenge = pkce()

        response = await authorize(
            client, challenge=challenge, redirect_uri="https://attacker.example/steal"
        )

        assert response.status_code == 403
        assert "not a redirect URI registered" in response.text

    async def test_the_refusal_does_not_redirect_to_the_address_it_refused(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """RFC 6749 §4.1.2.1. Bouncing the error off it makes an open redirector."""
        await make_client(session)
        _, challenge = pkce()

        response = await authorize(
            client, challenge=challenge, redirect_uri="https://attacker.example/steal"
        )

        assert "location" not in response.headers

    async def test_an_unknown_client_is_refused_and_does_not_register_itself(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        _, challenge = pkce()

        response = await authorize(client, challenge=challenge, client_id="invented")

        assert response.status_code == 404
        assert (
            await session.scalar(select(OAuthClient).where(OAuthClient.client_id == "invented"))
            is None
        )

    async def test_a_disabled_client_stops_working(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        registered, _ = await make_client(session)
        registered.disabled_at = datetime.now(UTC).replace(tzinfo=None)
        await session.commit()
        _, challenge = pkce()

        assert (await authorize(client, challenge=challenge)).status_code == 404

    async def test_a_loopback_port_may_differ_as_rfc_8252_requires(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """A native application is given its port by the operating system."""
        await make_client(session, redirect_uris=["http://127.0.0.1:1/callback"])
        await make_account(client)
        _, challenge = pkce()

        response = await authorize(
            client, challenge=challenge, redirect_uri="http://127.0.0.1:54321/callback"
        )

        assert response.status_code == 303
        assert "/app/authorize?request=" in response.headers["location"]

    async def test_the_loopback_exception_does_not_widen_the_path(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_client(session, redirect_uris=["http://127.0.0.1:1/callback"])
        _, challenge = pkce()

        response = await authorize(
            client, challenge=challenge, redirect_uri="http://127.0.0.1:54321/elsewhere"
        )

        assert response.status_code == 403

    async def test_the_loopback_exception_does_not_widen_to_another_host(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_client(session, redirect_uris=["http://127.0.0.1:1/callback"])
        _, challenge = pkce()

        response = await authorize(
            client, challenge=challenge, redirect_uri="http://attacker.example:80/callback"
        )

        assert response.status_code == 403

    @pytest.mark.parametrize(
        "redirect_uri",
        [
            # A browser reads the backslash as the slash ending the host, so
            # this goes to attacker.example, while a URI parser saw loopback.
            "http://attacker.example\\@127.0.0.1:54321/callback",
            "http://attacker.example%5C@127.0.0.1:54321/callback",
            "http://attacker.example@127.0.0.1:54321/callback",
            "http://127.0.0.1:54321\\@attacker.example/callback",
            "http://127.0.0.1:99999/callback",
        ],
    )
    async def test_the_loopback_exception_takes_nothing_but_a_port(
        self, client: httpx2.AsyncClient, session: AsyncSession, redirect_uri: str
    ) -> None:
        await make_client(session, redirect_uris=["http://127.0.0.1:1/callback"])
        _, challenge = pkce()

        response = await authorize(client, challenge=challenge, redirect_uri=redirect_uri)

        assert response.status_code == 403
        assert "location" not in response.headers

    async def test_plain_http_to_the_open_internet_cannot_be_registered(
        self, session: AsyncSession
    ) -> None:
        with pytest.raises(Exception, match="plain http"):
            await make_client(session, redirect_uris=["http://app.example.com/callback"])

    @pytest.mark.parametrize(
        "uri", ["javascript:alert(document.domain)", "data:text/html,x", "JavaScript:x", "file:/x"]
    )
    async def test_a_scheme_the_browser_runs_itself_cannot_be_registered(
        self, session: AsyncSession, uri: str
    ) -> None:
        """The consent screen sends the browser on with `location.assign`."""
        with pytest.raises(Exception, match="is not a redirect URI"):
            await make_client(session, redirect_uris=[uri])

    async def test_a_redirect_uri_with_a_fragment_cannot_be_registered(
        self, session: AsyncSession
    ) -> None:
        with pytest.raises(Exception, match="fragment"):
            await make_client(session, redirect_uris=["https://app.example.com/cb#token"])


class TestSigningInGoesThroughTheOneDoor:
    """``/oauth/authorize`` authenticates nobody, which is why it is safe.

    A second password form would be a second place for the second factor to be
    forgotten. Here there is no form at all: the browser is handed to the
    interface, which signs people in the way everything else does.
    """

    async def test_authorize_takes_no_credentials_and_hands_over_to_the_interface(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_client(session)
        _, challenge = pkce()

        response = await authorize(client, challenge=challenge)

        assert response.status_code == 303
        assert response.headers["location"].startswith("/app/authorize?request=")
        assert "password" not in response.text.lower()

    async def test_only_so_many_wait_for_an_answer_and_the_oldest_go(
        self,
        client: httpx2.AsyncClient,
        session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Anybody who knows an application's public id can start one, and each
        took up to 17 KB of the disk for a quarter of an hour."""
        monkeypatch.setattr(oauthserver, "MAX_PENDING", 3)
        other, _ = await make_client(session, client_id="other")
        await make_client(session)
        _, challenge = pkce()
        await authorize(client, challenge=challenge, client_id="other")

        for number in range(6):
            await authorize(client, challenge=challenge, state=f"state {number}")

        waiting = list(await session.scalars(select(OAuthAuthorizationRequest)))
        assert [entry.state for entry in waiting if entry.client_id != other.id] == [
            "state 3",
            "state 4",
            "state 5",
        ]
        assert len(waiting) == 4

    async def test_a_pending_authorization_cannot_be_read_without_a_cookie(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_client(session)
        _, challenge = pkce()
        started = await authorize(client, challenge=challenge)
        handle = started.headers["location"].split("request=")[1]

        response = await client.get(f"/web/oauth/pending/{handle}")

        assert response.status_code == 401

    async def test_an_account_with_a_second_factor_cannot_be_bypassed_here(
        self, client: httpx2.AsyncClient, session: AsyncSession, app: FastAPI
    ) -> None:
        """The hole this replaces: a password-only form beside the real one.

        There is no way to express the bypass as a request, because there is no
        endpoint that takes a password. Approving requires a session, and a
        session for an account with a confirmed authenticator is one that
        answered it.
        """
        await make_client(session)
        user_id = await make_account(client)
        user = await session.get(User, user_id)
        assert user is not None
        await webauth.enrol_totp(session, user, confirm_with=None)
        credential = await session.get(TotpCredential, user_id)
        assert credential is not None
        credential.confirmed = True
        await session.commit()

        # A fresh browser: signing in now owes a second factor.
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url="http://testserver"
        ) as fresh:
            signed_in = await fresh.post(
                "/web/auth/login", json={"username": "ada", "password": PASSWORD}
            )
            assert signed_in.status_code == 200
            assert signed_in.json()["needsFactor"] == "totp"

            _, challenge = pkce()
            started = await authorize(fresh, challenge=challenge)
            handle = started.headers["location"].split("request=")[1]

            refused = await fresh.post(
                f"/web/oauth/pending/{handle}", json={"approve": True}, headers=csrf(fresh)
            )

        assert refused.status_code == 401

    async def test_a_grant_reaching_a_library_needs_fresh_proof(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """It hands out a credential that outlives the session, so a browser
        somebody walked away from is not enough, as for an API key."""
        await make_client(session)
        await make_account(client)
        _, challenge = pkce()
        started = await authorize(client, challenge=challenge, scope="openid library.read")
        handle = started.headers["location"].split("request=")[1]

        unproved = await client.post(
            f"/web/oauth/pending/{handle}", json={"approve": True}, headers=csrf(client)
        )
        wrong = await client.post(
            f"/web/oauth/pending/{handle}",
            json={"approve": True, "currentPassword": "not it"},
            headers=csrf(client),
        )

        assert unproved.status_code == 403
        assert wrong.status_code == 403
        assert "code=" in await grant(client, handle)

    async def test_signing_in_somewhere_needs_no_fresh_proof(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_client(session)
        await make_account(client)
        _, challenge = pkce()
        started = await authorize(client, challenge=challenge, scope="openid profile")
        handle = started.headers["location"].split("request=")[1]

        response = await client.post(
            f"/web/oauth/pending/{handle}", json={"approve": True}, headers=csrf(client)
        )

        assert response.status_code == 200

    async def test_approving_needs_the_csrf_token(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_client(session)
        await make_account(client)
        _, challenge = pkce()
        started = await authorize(client, challenge=challenge)
        handle = started.headers["location"].split("request=")[1]

        response = await client.post(
            f"/web/oauth/pending/{handle}", json={"approve": True}, headers={CSRF_HEADER: "not it"}
        )

        assert response.status_code == 403


class TestTheConsentScreenDescribesTheStoredRequest:
    """What is shown comes from the store, never from the link that opened it."""

    async def test_it_reports_what_was_asked_for(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_client(session)
        await make_account(client)
        _, challenge = pkce()
        started = await authorize(client, challenge=challenge, scope="openid library.read")
        handle = started.headers["location"].split("request=")[1]

        described = (await client.get(f"/web/oauth/pending/{handle}")).json()

        assert described["name"] == "Notebook"
        assert described["clientId"] == "notebook"
        assert described["scopes"] == ["openid", "library.read"]
        assert described["alreadyGranted"] is False

    async def test_a_handle_that_was_never_issued_is_not_found(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_account(client)

        response = await client.get("/web/oauth/pending/invented")

        assert response.status_code == 404

    async def test_a_second_authorization_for_the_same_scopes_is_already_granted(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await full_flow(client, session)
        _, challenge = pkce()
        started = await authorize(client, challenge=challenge, scope="openid library.read")
        handle = started.headers["location"].split("request=")[1]

        described = (await client.get(f"/web/oauth/pending/{handle}")).json()

        assert described["alreadyGranted"] is True
        assert described["newScopes"] == []

    async def test_asking_for_more_reports_only_what_is_new(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await full_flow(client, session)
        _, challenge = pkce()
        started = await authorize(
            client, challenge=challenge, scope="openid library.read library.write"
        )
        handle = started.headers["location"].split("request=")[1]

        described = (await client.get(f"/web/oauth/pending/{handle}")).json()

        assert described["alreadyGranted"] is False
        assert described["newScopes"] == ["library.write"]


class TestScopesGrantExactlyWhatTheySay:
    """The hole this replaces let ``openid`` read every library on the instance."""

    async def test_openid_alone_reaches_no_library(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        tokens = await full_flow(client, session, scope="openid")
        user_id = (await only_user(session)).id

        response = await client.get(
            f"/users/{user_id}/items", headers=bearer(tokens["access_token"])
        )

        assert tokens["scope"] == "openid"
        assert response.status_code == 403

    async def test_openid_alone_reaches_no_file(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        tokens = await full_flow(client, session, scope="openid")
        user_id = (await only_user(session)).id

        response = await client.get(
            f"/users/{user_id}/items/AAAAAAAA/file", headers=bearer(tokens["access_token"])
        )

        assert response.status_code == 403

    async def test_openid_alone_answers_a_subject_and_nothing_else(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        tokens = await full_flow(client, session, scope="openid")

        claims = (
            await client.get("/oauth/userinfo", headers=bearer(tokens["access_token"]))
        ).json()

        assert set(claims) == {"sub"}

    async def test_a_token_is_read_with_its_grant_and_owner(
        self, app: FastAPI, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """One statement for the token, and none more for whose it is."""
        from tests.test_query_counts import capture_sql

        tokens = await full_flow(client, session, scope="openid profile")

        with capture_sql(app) as statements:
            response = await client.get("/oauth/userinfo", headers=bearer(tokens["access_token"]))

        assert response.json()["preferred_username"] == "ada"
        assert len(statements) == 1, "\n\n".join(statements)

    async def test_profile_adds_a_name_and_email_adds_an_address(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        tokens = await full_flow(client, session, scope="openid profile email")

        claims = (
            await client.get("/oauth/userinfo", headers=bearer(tokens["access_token"]))
        ).json()

        assert claims["preferred_username"] == "ada"
        assert claims["name"] == "Ada Lovelace"
        assert claims["email"] == "ada@example.org"
        assert claims["email_verified"] is False

    async def test_library_read_reads_and_does_not_write(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        tokens = await full_flow(client, session, scope="openid library.read")
        user_id = (await only_user(session)).id
        headers = bearer(tokens["access_token"])

        assert (await client.get(f"/users/{user_id}/items", headers=headers)).status_code == 200
        wrote = await client.post(
            f"/users/{user_id}/items",
            headers={**headers, "Zotero-Write-Token": "0" * 32},
            json=[{"itemType": "book", "title": "Refused"}],
        )
        assert wrote.status_code == 403

    async def test_library_read_alone_reaches_no_note(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """``notes.read`` was named on the consent screen and enforced nowhere.

        The note is *hidden* rather than emptied, which is upstream's shape:
        ``canAccessObject`` sends a note through the ``notes`` permission, so
        the item does not exist as far as this token is concerned. See
        ``tests/test_notes_and_files.py`` for the whole surface.
        """
        tokens = await full_flow(client, session, scope="openid library.read")
        user_id = (await only_user(session)).id
        headers = bearer(tokens["access_token"])

        await make_note(session, user_id)

        single = await client.get(f"/users/{user_id}/items/NOTE1234", headers=headers)
        listing = await client.get(f"/users/{user_id}/items", headers=headers)

        assert single.status_code == 404
        assert "confidential" not in listing.text

    async def test_notes_read_reaches_the_note_it_names(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """The teeth for the test above: the scope is what makes the difference."""
        tokens = await full_flow(client, session, scope="openid library.read notes.read")
        user_id = (await only_user(session)).id

        await make_note(session, user_id)

        single = await client.get(
            f"/users/{user_id}/items/NOTE1234", headers=bearer(tokens["access_token"])
        )

        assert single.status_code == 200
        assert single.json()["data"]["note"] == "<p>confidential</p>"

    async def test_library_read_alone_reaches_no_file(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """``openid`` alone being refused above proved only that reading is gated."""
        tokens = await full_flow(client, session, scope="openid library.read")
        user_id = (await only_user(session)).id
        headers = bearer(tokens["access_token"])

        await make_attachment(session, user_id)

        assert (
            await client.get(f"/users/{user_id}/items/ATTA1234/file", headers=headers)
        ).status_code == 403
        assert (
            await client.get(f"/users/{user_id}/items/ATTA1234/file/content", headers=headers)
        ).status_code == 403
        assert (
            await client.get(f"/users/{user_id}/items/ATTA1234/file/view", headers=headers)
        ).status_code == 403
        # The attachment item is not the file. Only the bytes are withheld.
        assert (
            await client.get(f"/users/{user_id}/items/ATTA1234", headers=headers)
        ).status_code == 200

    async def test_files_read_reaches_the_attachment_it_names(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """The teeth for the test above."""
        tokens = await full_flow(client, session, scope="openid library.read files.read")
        user_id = (await only_user(session)).id

        await make_attachment(session, user_id)

        response = await client.get(
            f"/users/{user_id}/items/ATTA1234/file/content",
            headers=bearer(tokens["access_token"]),
        )

        # No bytes were ever stored, so the file is missing rather than refused
        # -- which is the distinction being tested.
        assert response.status_code == 404

    async def test_library_write_reaches_the_library(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        tokens = await full_flow(client, session, scope="openid library.read library.write")
        user_id = (await only_user(session)).id

        wrote = await client.post(
            f"/users/{user_id}/items",
            headers={**bearer(tokens["access_token"]), "Zotero-Write-Token": "0" * 32},
            json=[{"itemType": "book", "title": "Allowed"}],
        )

        assert wrote.status_code == 200

    async def test_write_without_read_is_refused_rather_than_silently_useless(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_client(session)
        _, challenge = pkce()

        response = await authorize(client, challenge=challenge, scope="openid library.write")

        assert response.status_code == 303
        assert "error=invalid_scope" in response.headers["location"]

    async def test_a_scope_the_client_is_not_registered_for_is_refused(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_client(session, scopes="openid library.read")
        _, challenge = pkce()

        response = await authorize(
            client, challenge=challenge, scope="openid library.read library.write"
        )

        assert "error=invalid_scope" in response.headers["location"]

    async def test_an_unknown_scope_is_refused_rather_than_dropped(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """An application asking for annotations.write has a belief about this server."""
        await make_client(session)
        _, challenge = pkce()

        response = await authorize(client, challenge=challenge, scope="openid annotations.write")

        assert "error=invalid_scope" in response.headers["location"]

    async def test_a_scope_error_goes_to_the_registered_address(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """Once the address is known good, the application is told at it."""
        await make_client(session)
        _, challenge = pkce()

        response = await authorize(client, challenge=challenge, scope="openid nonsense")

        assert response.headers["location"].startswith(REDIRECT)
        assert "state=opaque-state" in response.headers["location"]


class TestWhatAnApplicationGetsBack:
    """An application compares ``state`` and ``nonce`` with what it sent."""

    async def test_a_long_state_and_nonce_come_back_whole(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        state, nonce = "s" * 4096, "n" * 4096
        tokens = await full_flow(client, session, nonce=nonce)
        _, challenge = pkce()

        started = await authorize(client, challenge=challenge, state=state)
        redirect = await grant(client, started.headers["location"].split("request=")[1])

        assert claims_of(tokens["id_token"])["nonce"] == nonce
        assert f"state={state}" in redirect.split("&")

    @pytest.mark.parametrize("name", ["state", "nonce"])
    async def test_one_too_long_is_refused_rather_than_cut(
        self, client: httpx2.AsyncClient, session: AsyncSession, name: str
    ) -> None:
        await make_client(session)
        _, challenge = pkce()

        response = await authorize(client, challenge=challenge, **{name: "x" * 4097})

        assert "error=invalid_request" in response.headers["location"]


class TestPkceCannotBeTurnedOff:
    async def test_plain_is_refused(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_client(session)
        _, challenge = pkce()

        response = await authorize(client, challenge=challenge, method="plain")

        assert "error=invalid_request" in response.headers["location"]

    async def test_plain_is_not_advertised(self, client: httpx2.AsyncClient) -> None:
        document = (await client.get("/.well-known/openid-configuration")).json()

        assert document["code_challenge_methods_supported"] == ["S256"]

    async def test_a_missing_challenge_is_refused(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_client(session)

        response = await authorize(client, challenge="")

        assert "error=invalid_request" in response.headers["location"]

    async def test_a_non_ascii_challenge_is_refused(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_client(session)
        response = await authorize(client, challenge="é" * 43)
        assert "error=invalid_request" in response.headers["location"]

    @pytest.mark.parametrize("wrong_verifier", ["a" * 48, "é" * 48])
    async def test_the_wrong_verifier_does_not_redeem_the_code(
        self, client: httpx2.AsyncClient, session: AsyncSession, wrong_verifier: str
    ) -> None:
        await make_client(session)
        await make_account(client)
        _, challenge = pkce()
        started = await authorize(client, challenge=challenge)
        handle = started.headers["location"].split("request=")[1]
        redirect = await grant(client, handle)

        response = await client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "client_id": "notebook",
                "code": code_from(redirect),
                "code_verifier": wrong_verifier,
                "redirect_uri": REDIRECT,
            },
        )

        assert response.status_code == 400
        assert response.json()["error"] == "invalid_grant"


class TestTheAuthorizationCode:
    async def test_the_whole_flow_produces_a_working_token(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        tokens = await full_flow(client, session)
        user_id = (await only_user(session)).id

        response = await client.get(
            f"/users/{user_id}/items", headers=bearer(tokens["access_token"])
        )

        assert response.status_code == 200
        assert tokens["token_type"] == "Bearer"
        assert tokens["expires_in"] == 3600

    async def test_a_code_is_single_use(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_client(session)
        await make_account(client)
        verifier, challenge = pkce()
        started = await authorize(client, challenge=challenge)
        handle = started.headers["location"].split("request=")[1]
        redirect = await grant(client, handle)
        body = {
            "grant_type": "authorization_code",
            "client_id": "notebook",
            "code": code_from(redirect),
            "code_verifier": verifier,
            "redirect_uri": REDIRECT,
        }
        assert (await client.post("/oauth/token", data=body)).status_code == 200

        replayed = await client.post("/oauth/token", data=body)

        assert replayed.status_code == 400
        assert replayed.json()["error"] == "invalid_grant"

    async def test_replaying_a_code_revokes_what_the_first_exchange_produced(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """RFC 6749 §4.1.2. The assertion, not just that the replay is refused."""
        await make_client(session)
        user_id = await make_account(client)
        verifier, challenge = pkce()
        started = await authorize(client, challenge=challenge)
        handle = started.headers["location"].split("request=")[1]
        redirect = await grant(client, handle)
        body = {
            "grant_type": "authorization_code",
            "client_id": "notebook",
            "code": code_from(redirect),
            "code_verifier": verifier,
            "redirect_uri": REDIRECT,
        }
        first = (await client.post("/oauth/token", data=body)).json()
        assert (
            await client.get(f"/users/{user_id}/items", headers=bearer(first["access_token"]))
        ).status_code == 200

        await client.post("/oauth/token", data=body)

        after = await client.get(f"/users/{user_id}/items", headers=bearer(first["access_token"]))
        assert after.status_code == 403

    async def test_a_mismatched_redirect_uri_is_refused_at_the_exchange(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_client(session, redirect_uris=[REDIRECT, "https://app.example.com/other"])
        await make_account(client)
        verifier, challenge = pkce()
        started = await authorize(client, challenge=challenge)
        handle = started.headers["location"].split("request=")[1]
        redirect = await grant(client, handle)

        response = await client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "client_id": "notebook",
                "code": code_from(redirect),
                "code_verifier": verifier,
                "redirect_uri": "https://app.example.com/other",
            },
        )

        assert response.status_code == 400
        assert response.json()["error"] == "invalid_grant"

    async def test_another_client_cannot_spend_the_code(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_client(session)
        await make_client(session, client_id="thief", redirect_uris=["https://thief.example/cb"])
        await make_account(client)
        verifier, challenge = pkce()
        started = await authorize(client, challenge=challenge)
        handle = started.headers["location"].split("request=")[1]
        redirect = await grant(client, handle)

        response = await client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "client_id": "thief",
                "code": code_from(redirect),
                "code_verifier": verifier,
                "redirect_uri": REDIRECT,
            },
        )

        assert response.status_code == 400
        assert response.json()["error"] == "invalid_grant"

    async def test_an_expired_code_is_refused(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_client(session)
        await make_account(client)
        verifier, challenge = pkce()
        started = await authorize(client, challenge=challenge)
        handle = started.headers["location"].split("request=")[1]
        redirect = await grant(client, handle)

        stored = await session.scalar(select(OAuthCode))
        assert stored is not None
        stored.expires = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=1)
        await session.commit()

        response = await client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "client_id": "notebook",
                "code": code_from(redirect),
                "code_verifier": verifier,
                "redirect_uri": REDIRECT,
            },
        )

        assert response.json()["error"] == "invalid_grant"

    async def test_refusing_tells_the_application_rather_than_leaving_it_waiting(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_client(session)
        await make_account(client)
        _, challenge = pkce()
        started = await authorize(client, challenge=challenge)
        handle = started.headers["location"].split("request=")[1]

        redirect = await grant(client, handle, approve=False)

        assert redirect.startswith(REDIRECT)
        assert "error=access_denied" in redirect
        assert "state=opaque-state" in redirect


class TestTheIdToken:
    async def test_it_is_issued_only_when_openid_was_asked_for(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        with_openid = await full_flow(client, session, scope="openid library.read")
        assert "id_token" in with_openid

    async def test_it_verifies_under_the_published_key_set(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """The check a client makes. Anything less does not test a signature."""
        tokens = await full_flow(client, session, scope="openid")
        keys = (await client.get("/oauth/jwks.json")).json()["keys"]

        header_segment, payload_segment, signature_segment = tokens["id_token"].split(".")
        header = json.loads(base64.urlsafe_b64decode(header_segment + "=="))
        jwk = next(key for key in keys if key["kid"] == header["kid"])
        public = rsa.RSAPublicNumbers(
            e=int.from_bytes(base64.urlsafe_b64decode(jwk["e"] + "=="), "big"),
            n=int.from_bytes(base64.urlsafe_b64decode(jwk["n"] + "==="), "big"),
        ).public_key()

        public.verify(
            base64.urlsafe_b64decode(signature_segment + "=" * (-len(signature_segment) % 4)),
            f"{header_segment}.{payload_segment}".encode("ascii"),
            padding.PKCS1v15(),
            hashes.SHA256(),
        )
        assert header["alg"] == "RS256"

    async def test_a_tampered_id_token_does_not_verify(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """What gives the test above its teeth."""
        from cryptography.exceptions import InvalidSignature

        tokens = await full_flow(client, session, scope="openid")
        keys = (await client.get("/oauth/jwks.json")).json()["keys"]
        header_segment, _, signature_segment = tokens["id_token"].split(".")
        header = json.loads(base64.urlsafe_b64decode(header_segment + "=="))
        jwk = next(key for key in keys if key["kid"] == header["kid"])
        public = rsa.RSAPublicNumbers(
            e=int.from_bytes(base64.urlsafe_b64decode(jwk["e"] + "=="), "big"),
            n=int.from_bytes(base64.urlsafe_b64decode(jwk["n"] + "==="), "big"),
        ).public_key()
        forged = base64.urlsafe_b64encode(b'{"sub":"999"}').decode().rstrip("=")

        with pytest.raises(InvalidSignature):
            public.verify(
                base64.urlsafe_b64decode(signature_segment + "=" * (-len(signature_segment) % 4)),
                f"{header_segment}.{forged}".encode("ascii"),
                padding.PKCS1v15(),
                hashes.SHA256(),
            )

    async def test_its_claims_say_who_issued_it_and_for_whom(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        tokens = await full_flow(client, session, scope="openid", nonce="n-0S6_WzA2Mj")
        user_id = (await only_user(session)).id

        claims = json.loads(base64.urlsafe_b64decode(tokens["id_token"].split(".")[1] + "=="))

        assert claims["iss"] == PUBLIC_URL
        assert claims["aud"] == "notebook"
        assert claims["sub"] == str(user_id)
        assert claims["nonce"] == "n-0S6_WzA2Mj"
        assert claims["exp"] > claims["iat"]
        assert "auth_time" in claims

    async def test_auth_time_is_when_the_browser_proved_itself(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """Not when consent was clicked: a relying party compares it with the
        ``max_age`` it wanted, and altero's own federation trusts it as proof
        of a fresh sign-in."""
        await make_client(session)
        await make_account(client)
        signed_in = datetime.now(UTC).replace(tzinfo=None, microsecond=0) - timedelta(days=365)
        browser = await session.scalar(select(WebSession))
        assert browser is not None
        browser.created = signed_in
        await session.commit()

        stale = claims_of((await walk_flow(client, scope="openid"))["id_token"])
        # Approving a library asks for the password, which is a proof just now.
        fresh = claims_of((await walk_flow(client, scope="openid library.read"))["id_token"])

        assert stale["auth_time"] == int(signed_in.replace(tzinfo=UTC).timestamp())
        assert fresh["auth_time"] >= int(datetime.now(UTC).timestamp()) - 60

    async def test_the_at_hash_ties_it_to_the_access_token(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        tokens = await full_flow(client, session, scope="openid")

        claims = json.loads(base64.urlsafe_b64decode(tokens["id_token"].split(".")[1] + "=="))

        digest = hashlib.sha256(tokens["access_token"].encode("ascii")).digest()
        expected = base64.urlsafe_b64encode(digest[:16]).decode().rstrip("=")
        assert claims["at_hash"] == expected

    async def test_identity_claims_are_gated_by_scope(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        tokens = await full_flow(client, session, scope="openid")

        claims = json.loads(base64.urlsafe_b64decode(tokens["id_token"].split(".")[1] + "=="))

        assert "email" not in claims
        assert "preferred_username" not in claims


class TestRefreshRotation:
    async def test_a_refresh_produces_a_new_pair(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        first = await full_flow(client, session)

        second = (
            await client.post(
                "/oauth/token",
                data={
                    "grant_type": "refresh_token",
                    "client_id": "notebook",
                    "refresh_token": first["refresh_token"],
                },
            )
        ).json()

        assert second["access_token"] != first["access_token"]
        assert second["refresh_token"] != first["refresh_token"]
        assert second["scope"] == first["scope"]

    async def test_replaying_a_rotated_refresh_token_kills_the_whole_family(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """The assertion that matters: the token rotated *to* must also die."""
        first = await full_flow(client, session)
        user_id = (await only_user(session)).id
        second = (
            await client.post(
                "/oauth/token",
                data={
                    "grant_type": "refresh_token",
                    "client_id": "notebook",
                    "refresh_token": first["refresh_token"],
                },
            )
        ).json()
        assert (
            await client.get(f"/users/{user_id}/items", headers=bearer(second["access_token"]))
        ).status_code == 200

        replayed = await client.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "client_id": "notebook",
                "refresh_token": first["refresh_token"],
            },
        )

        assert replayed.status_code == 400
        after = await client.get(f"/users/{user_id}/items", headers=bearer(second["access_token"]))
        assert after.status_code == 403
        again = await client.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "client_id": "notebook",
                "refresh_token": second["refresh_token"],
            },
        )
        assert again.status_code == 400

    async def test_an_expired_refresh_token_is_refused(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        tokens = await full_flow(client, session)
        stored = await session.scalar(select(OAuthToken).where(OAuthToken.kind == "refresh"))
        assert stored is not None
        stored.expires = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=1)
        await session.commit()

        response = await client.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "client_id": "notebook",
                "refresh_token": tokens["refresh_token"],
            },
        )

        assert response.json()["error"] == "invalid_grant"

    async def test_another_client_cannot_rotate_it(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        tokens = await full_flow(client, session)
        await make_client(session, client_id="thief", redirect_uris=["https://thief.example/cb"])

        response = await client.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "client_id": "thief",
                "refresh_token": tokens["refresh_token"],
            },
        )

        assert response.json()["error"] == "invalid_grant"

    async def test_an_unsupported_grant_type_says_so(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        response = await client.post(
            "/oauth/token", data={"grant_type": "password", "client_id": "notebook"}
        )

        assert response.status_code == 400
        assert response.json()["error"] == "unsupported_grant_type"


class TestConfidentialClients:
    async def test_the_secret_is_required(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        _, secret = await make_client(session, confidential=True)
        assert secret is not None
        await make_account(client)
        verifier, challenge = pkce()
        started = await authorize(client, challenge=challenge)
        handle = started.headers["location"].split("request=")[1]
        redirect = await grant(client, handle)

        without = await client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "client_id": "notebook",
                "code": code_from(redirect),
                "code_verifier": verifier,
                "redirect_uri": REDIRECT,
            },
        )

        assert without.status_code == 401
        assert without.json()["error"] == "invalid_client"

    async def test_the_right_secret_works(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        _, secret = await make_client(session, confidential=True)
        await make_account(client)
        verifier, challenge = pkce()
        started = await authorize(client, challenge=challenge)
        handle = started.headers["location"].split("request=")[1]
        redirect = await grant(client, handle)

        response = await client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "client_id": "notebook",
                "client_secret": secret,
                "code": code_from(redirect),
                "code_verifier": verifier,
                "redirect_uri": REDIRECT,
            },
        )

        assert response.status_code == 200

    async def test_the_secret_is_stored_only_as_a_hash(self, session: AsyncSession) -> None:
        registered, secret = await make_client(session, confidential=True)

        assert secret is not None
        assert registered.secret_hash is not None
        assert secret not in registered.secret_hash

    async def approved(self, client: httpx2.AsyncClient) -> tuple[str, str]:
        """Walk consent; return the code and its verifier."""
        verifier, challenge = pkce()
        started = await authorize(client, challenge=challenge)
        handle = started.headers["location"].split("request=")[1]
        return code_from(await grant(client, handle)), verifier

    async def exchange(
        self, client: httpx2.AsyncClient, approved: tuple[str, str], secret: str | None
    ) -> httpx2.Response:
        code, verifier = approved
        return await client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "client_id": "notebook",
                "client_secret": secret or "",
                "code": code,
                "code_verifier": verifier,
                "redirect_uri": REDIRECT,
            },
        )

    async def exchange_with(
        self, client: httpx2.AsyncClient, secret: str | None
    ) -> httpx2.Response:
        return await self.exchange(client, await self.approved(client), secret)

    async def test_checking_it_costs_no_password_hash(
        self, client: httpx2.AsyncClient, session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A secret is 256 random bits, which nobody guesses: Argon2 bought
        nothing and gave every unauthenticated token request 64 MiB of work,
        from the pool sign-in waits on."""
        _, secret = await make_client(session, confidential=True)
        await make_account(client)
        first, second = await self.approved(client), await self.approved(client)

        async def refused(*args: object) -> bool:
            raise AssertionError("a client secret was checked as a password")

        monkeypatch.setattr(passwords, "verify_password_async", refused)

        assert (await self.exchange(client, first, "wrong")).status_code == 401
        assert (await self.exchange(client, second, secret)).status_code == 200

    async def test_a_secret_from_an_earlier_release_still_works_and_is_replaced(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        registered, secret = await make_client(session, confidential=True)
        assert secret is not None
        registered.secret_hash = passwords.hash_password(secret)
        await session.commit()
        await make_account(client)

        assert (await self.exchange_with(client, "wrong")).status_code == 401
        assert (await self.exchange_with(client, secret)).status_code == 200
        await session.refresh(registered)
        assert registered.secret_hash is not None
        assert registered.secret_hash.startswith("sha256$")
        assert (await self.exchange_with(client, secret)).status_code == 200

    async def test_the_secret_may_be_presented_as_http_basic(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        _, secret = await make_client(session, confidential=True)
        assert secret is not None
        await make_account(client)
        verifier, challenge = pkce()
        started = await authorize(client, challenge=challenge)
        handle = started.headers["location"].split("request=")[1]
        redirect = await grant(client, handle)

        response = await client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "client_id": "notebook",
                "code": code_from(redirect),
                "code_verifier": verifier,
                "redirect_uri": REDIRECT,
            },
            headers=basic("notebook", secret),
        )

        assert response.status_code == 200, response.text

    async def test_basic_authenticates_a_refresh_as_well(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        _, secret = await make_client(session, confidential=True)
        assert secret is not None
        await make_account(client)
        verifier, challenge = pkce()
        started = await authorize(client, challenge=challenge)
        handle = started.headers["location"].split("request=")[1]
        redirect = await grant(client, handle)
        first = await client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "client_id": "notebook",
                "code": code_from(redirect),
                "code_verifier": verifier,
                "redirect_uri": REDIRECT,
            },
            headers=basic("notebook", secret),
        )
        assert first.status_code == 200, first.text

        response = await client.post(
            "/oauth/token",
            data={"grant_type": "refresh_token", "refresh_token": first.json()["refresh_token"]},
            headers=basic("notebook", secret),
        )

        assert response.status_code == 200, response.text

    async def test_a_wrong_secret_in_the_header_is_refused(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_client(session, confidential=True)

        response = await client.post(
            "/oauth/token",
            data={"grant_type": "refresh_token", "refresh_token": "nonsense"},
            headers=basic("notebook", "not the secret"),
        )

        assert response.status_code == 401
        assert response.json()["error"] == "invalid_client"

    async def test_presenting_the_secret_in_both_places_is_refused(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """RFC 6749 §2.3: a client uses one authentication method per request.

        Refused rather than resolved, because the two could disagree and
        picking a winner is picking which of them the operator meant.
        """
        _, secret = await make_client(session, confidential=True)
        assert secret is not None

        response = await client.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": "nonsense",
                "client_secret": secret,
            },
            headers=basic("notebook", secret),
        )

        assert response.status_code == 400
        assert response.json()["error"] == "invalid_request"

    async def test_a_client_id_that_contradicts_the_header_is_refused(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        _, secret = await make_client(session, confidential=True)
        assert secret is not None

        response = await client.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": "nonsense",
                "client_id": "somebody-else",
            },
            headers=basic("notebook", secret),
        )

        assert response.status_code == 400
        assert response.json()["error"] == "invalid_request"

    async def test_the_same_client_id_in_both_places_is_accepted(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """Naming the client in the body as well is not a second method.

        Which matters, because sending ``client_id`` in the form beside a Basic
        header is what several client libraries do.
        """
        _, secret = await make_client(session, confidential=True)
        assert secret is not None

        response = await client.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": "nonsense",
                "client_id": "notebook",
            },
            headers=basic("notebook", secret),
        )

        assert response.json()["error"] == "invalid_grant"

    async def test_a_header_that_is_not_base64_is_refused(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_client(session, confidential=True)

        response = await client.post(
            "/oauth/token",
            data={"grant_type": "refresh_token", "refresh_token": "nonsense"},
            headers={"Authorization": "Basic not-base64-at-all!!"},
        )

        assert response.status_code == 401
        assert response.json()["error"] == "invalid_client"
        # The reason, not only the refusal: a header nobody could read and a
        # secret that is merely wrong are both invalid_client, so asserting the
        # status alone would pass just as well if the header were ignored.
        assert "Basic credentials" in response.json()["error_description"]

    async def test_a_header_with_no_colon_is_refused(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_client(session, confidential=True)

        response = await client.post(
            "/oauth/token",
            data={"grant_type": "refresh_token", "refresh_token": "nonsense"},
            headers=raw_basic("notebook-and-no-secret"),
        )

        assert response.status_code == 401
        assert response.json()["error"] == "invalid_client"
        assert "do not separate" in response.json()["error_description"]

    async def test_the_credentials_are_percent_decoded(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """RFC 6749 §2.3.1 form-encodes both values before base64.

        ``invalid_grant`` rather than ``invalid_client`` is the assertion: the
        deliberately unusable refresh token is what the request fails on, which
        means the client authenticated.
        """
        _, secret = await make_client(session, client_id="note+book", confidential=True)
        assert secret is not None

        response = await client.post(
            "/oauth/token",
            data={"grant_type": "refresh_token", "refresh_token": "nonsense"},
            headers=raw_basic(f"note%2Bbook:{secret}"),
        )

        assert response.json()["error"] == "invalid_grant"

    async def test_a_plus_is_not_read_as_a_space(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """The other half of the decision above, and the reason it is not
        ``unquote_plus``: a client that skipped the form-encoding still works,
        where turning ``+`` into a space would refuse it.
        """
        _, secret = await make_client(session, client_id="note+book", confidential=True)
        assert secret is not None

        response = await client.post(
            "/oauth/token",
            data={"grant_type": "refresh_token", "refresh_token": "nonsense"},
            headers=raw_basic(f"note+book:{secret}"),
        )

        assert response.json()["error"] == "invalid_grant"

    async def test_a_public_client_needs_no_header(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """PKCE is what authenticates a public client, and it is required."""
        await make_client(session)

        response = await client.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": "nonsense",
                "client_id": "notebook",
            },
        )

        assert response.json()["error"] == "invalid_grant"


class TestRevocation:
    @pytest.mark.parametrize("kind", ["access_token", "refresh_token"])
    @pytest.mark.parametrize("method", ["basic", "post", "missing", "wrong"])
    async def test_confidential_client_revocation_authenticates_the_client(
        self, client: httpx2.AsyncClient, session: AsyncSession, method: str, kind: str
    ) -> None:
        _, secret = await make_client(session, confidential=True)
        assert secret is not None
        user_id = await make_account(client)
        verifier, challenge = pkce()
        started = await authorize(client, challenge=challenge)
        redirect = await grant(client, started.headers["location"].split("request=")[1])
        issued = await client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code_from(redirect),
                "code_verifier": verifier,
                "redirect_uri": REDIRECT,
            },
            headers=basic("notebook", secret),
        )
        assert issued.status_code == 200
        tokens = issued.json()
        data = {"token": tokens[kind]}
        headers = {}
        if method == "basic":
            headers = basic("notebook", secret)
        else:
            data["client_id"] = "notebook"
            if method != "missing":
                data["client_secret"] = secret if method == "post" else "wrong"
        response = await client.post("/oauth/revoke", data=data, headers=headers)
        allowed = method in {"basic", "post"}
        assert response.status_code == (200 if allowed else 401)
        if not allowed:
            assert response.json()["error"] == "invalid_client"
        access = await client.get(f"/users/{user_id}/items", headers=bearer(tokens["access_token"]))
        assert access.status_code == (403 if allowed else 200)

    async def test_revoking_an_access_token_stops_it(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        tokens = await full_flow(client, session)
        user_id = (await only_user(session)).id

        await client.post(
            "/oauth/revoke", data={"client_id": "notebook", "token": tokens["access_token"]}
        )

        response = await client.get(
            f"/users/{user_id}/items", headers=bearer(tokens["access_token"])
        )
        assert response.status_code == 403

    async def test_revoking_a_refresh_token_takes_the_access_token_with_it(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        tokens = await full_flow(client, session)
        user_id = (await only_user(session)).id

        await client.post(
            "/oauth/revoke", data={"client_id": "notebook", "token": tokens["refresh_token"]}
        )

        response = await client.get(
            f"/users/{user_id}/items", headers=bearer(tokens["access_token"])
        )
        assert response.status_code == 403

    async def test_an_unknown_token_still_answers_200(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """RFC 7009 §2.2: an error here would answer whether a string is live."""
        await make_client(session)
        response = await client.post(
            "/oauth/revoke", data={"client_id": "notebook", "token": "not a token"}
        )

        assert response.status_code == 200


class TestDisablingAnApplicationStopsItsTokens:
    async def test_an_access_token_stops_working_at_once(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """`altero oauth disable` says its tokens stop working immediately; an
        access token went on for the rest of its hour."""
        tokens = await full_flow(client, session)
        user_id = (await only_user(session)).id
        registered = await session.scalar(
            select(OAuthClient).where(OAuthClient.client_id == "notebook")
        )
        assert registered is not None
        registered.disabled_at = datetime.now(UTC).replace(tzinfo=None)
        await session.commit()

        items = await client.get(f"/users/{user_id}/items", headers=bearer(tokens["access_token"]))
        userinfo = await client.get("/oauth/userinfo", headers=bearer(tokens["access_token"]))

        assert items.status_code in (401, 403)
        assert userinfo.status_code == 403


class TestSuspensionReachesATokenToo:
    async def test_a_suspended_account_stops_the_token(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """The half of a suspension that matters: enforced at every credential."""
        tokens = await full_flow(client, session)
        user_id = (await only_user(session)).id
        user = await session.get(User, user_id)
        assert user is not None
        user.disabled_at = datetime.now(UTC).replace(tzinfo=None)
        await session.commit()

        response = await client.get(
            f"/users/{user_id}/items", headers=bearer(tokens["access_token"])
        )

        assert response.status_code == 403

    async def test_a_suspended_account_cannot_refresh(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        tokens = await full_flow(client, session)
        user = await only_user(session)
        user.disabled_at = datetime.now(UTC).replace(tzinfo=None)
        await session.commit()

        response = await client.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "client_id": "notebook",
                "refresh_token": tokens["refresh_token"],
            },
        )

        assert response.json()["error"] == "invalid_grant"


class TestConnectedApplications:
    async def test_the_grant_is_listed(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await full_flow(client, session)

        listed = (await client.get("/web/oauth/authorizations")).json()

        assert len(listed) == 1
        assert listed[0]["name"] == "Notebook"
        assert listed[0]["scopes"] == ["openid", "library.read"]
        assert listed[0]["activeTokens"] == 1

    async def test_disconnecting_stops_the_token_at_once(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        tokens = await full_flow(client, session)
        user_id = (await only_user(session)).id
        listed = (await client.get("/web/oauth/authorizations")).json()

        removed = await client.delete(
            f"/web/oauth/authorizations/{listed[0]['id']}", headers=csrf(client)
        )

        assert removed.status_code == 204
        after = await client.get(f"/users/{user_id}/items", headers=bearer(tokens["access_token"]))
        assert after.status_code == 403

    async def test_disconnecting_needs_the_csrf_token(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await full_flow(client, session)
        listed = (await client.get("/web/oauth/authorizations")).json()

        response = await client.delete(
            f"/web/oauth/authorizations/{listed[0]['id']}", headers={CSRF_HEADER: "not it"}
        )

        assert response.status_code == 403

    async def test_somebody_elses_authorization_cannot_be_withdrawn(
        self, client: httpx2.AsyncClient, session: AsyncSession, app: FastAPI
    ) -> None:
        await full_flow(client, session)
        listed = (await client.get("/web/oauth/authorizations")).json()
        theirs = listed[0]["id"]

        # Registration is open for the first account only, so the second one is
        # made the way an operator would and signs in through the usual door.
        grace = await admin.create_user(session, username="grace", display_name="Grace")
        await session.commit()
        await webauth.set_password(session, grace, PASSWORD)

        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url="http://testserver"
        ) as other:
            signed_in = await other.post(
                "/web/auth/login", json={"username": "grace", "password": PASSWORD}
            )
            assert signed_in.status_code == 200, signed_in.text
            response = await other.delete(
                f"/web/oauth/authorizations/{theirs}", headers=csrf(other)
            )

        assert response.status_code == 404

    async def test_authorizations_need_a_cookie(self, client: httpx2.AsyncClient) -> None:
        assert (await client.get("/web/oauth/authorizations")).status_code == 401


class TestDiscovery:
    async def test_both_well_known_paths_serve_the_same_document(
        self, client: httpx2.AsyncClient
    ) -> None:
        oidc = await client.get("/.well-known/openid-configuration")
        oauth = await client.get("/.well-known/oauth-authorization-server")

        assert oidc.status_code == 200
        assert oidc.json() == oauth.json()

    async def test_it_names_everything_a_client_needs(self, client: httpx2.AsyncClient) -> None:
        document = (await client.get("/.well-known/openid-configuration")).json()

        for required in (
            "issuer",
            "authorization_endpoint",
            "token_endpoint",
            "jwks_uri",
            "subject_types_supported",
            "id_token_signing_alg_values_supported",
            "response_types_supported",
        ):
            assert required in document, required
        assert document["id_token_signing_alg_values_supported"] == ["RS256"]

    async def test_it_names_the_client_authentication_methods_it_accepts(
        self, client: httpx2.AsyncClient
    ) -> None:
        document = (await client.get("/.well-known/openid-configuration")).json()

        assert document["token_endpoint_auth_methods_supported"] == [
            "none",
            "client_secret_basic",
            "client_secret_post",
        ]

    async def test_the_key_set_holds_a_usable_key(self, client: httpx2.AsyncClient) -> None:
        keys = (await client.get("/oauth/jwks.json")).json()["keys"]

        assert len(keys) == 1
        assert keys[0]["kty"] == "RSA"
        assert keys[0]["use"] == "sig"
        assert keys[0]["alg"] == "RS256"
        assert keys[0]["kid"]

    async def test_a_rotated_key_is_still_published(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """Otherwise every token issued before a rotation stops verifying."""
        before = (await client.get("/oauth/jwks.json")).json()["keys"][0]["kid"]

        await oauthserver.rotate_signing_key(session)

        keys = (await client.get("/oauth/jwks.json")).json()["keys"]
        assert {key["kid"] for key in keys} >= {before}
        assert len(keys) == 2


class TestTheIssuerIsNotTakenFromTheRequest:
    """A ``Host`` header must not decide what this server calls itself."""

    async def test_the_issuer_comes_from_the_setting(self, client: httpx2.AsyncClient) -> None:
        document = (
            await client.get(
                "/.well-known/openid-configuration", headers={"Host": "attacker.example"}
            )
        ).json()

        assert document["issuer"] == PUBLIC_URL
        assert document["token_endpoint"].startswith(PUBLIC_URL)

    async def test_without_the_setting_the_server_refuses_rather_than_guesses(
        self, tmp_path: Path
    ) -> None:
        bare = create_app(
            Settings(
                database_url=f"sqlite+aiosqlite:///{tmp_path / 'bare.sqlite'}",
                storage_path=tmp_path / "storage",
            )
        )
        await bare.state.database.create_all()
        try:
            async with httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=bare), base_url="http://testserver"
            ) as anonymous:
                response = await anonymous.get("/.well-known/openid-configuration")
        finally:
            await bare.state.database.dispose()

        assert response.status_code == 400
        assert "ALTERO_PUBLIC_URL" in response.text


class TestTheApiKeyPathIsUntouched:
    """The v3 API gained a credential; it did not lose one, and cookies still bounce."""

    async def test_an_api_key_still_works(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_account(client)
        key = await admin.create_api_key(session, username="ada", name="laptop")

        response = await client.get("/users/1/items", headers={"Zotero-API-Key": key.key})

        assert response.status_code == 200

    async def test_a_session_cookie_still_does_not_authenticate_a_v3_request(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """The rule OAuth did not widen: a cookie is still not a v3 credential."""
        await full_flow(client, session)
        assert client.cookies.get("altero_session")

        response = await client.get("/users/1/items")

        assert response.status_code == 403

    async def test_an_access_token_does_not_authenticate_a_web_request(
        self, client: httpx2.AsyncClient, session: AsyncSession, app: FastAPI
    ) -> None:
        """And not the other way round either: /web is the cookie's alone."""
        tokens = await full_flow(client, session)

        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url="http://testserver"
        ) as anonymous:
            response = await anonymous.get(
                "/web/auth/session", headers=bearer(tokens["access_token"])
            )

        assert response.status_code == 401

    async def test_a_token_cannot_manage_api_keys(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """/keys is about a key as an object, and a token is not one."""
        tokens = await full_flow(client, session)

        response = await client.get("/keys/current", headers=bearer(tokens["access_token"]))

        assert response.status_code == 403

    async def test_a_token_cannot_delete_a_key(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        tokens = await full_flow(client, session)

        response = await client.delete("/keys/current", headers=bearer(tokens["access_token"]))

        assert response.status_code == 403


class TestHousekeeping:
    async def test_expired_rows_are_swept(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await full_flow(client, session)
        for row in await session.scalars(select(OAuthToken)):
            row.expires = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=1)
        await session.commit()

        removed = await oauthserver.prune(session)

        assert removed >= 2
        assert (await session.scalars(select(OAuthToken))).all() == []


class TestTheGroupsClaim:
    """Which groups somebody is in, told to an application that may sign them in.

    An identity scope, so it sits beside ``profile`` and ``email`` and reaches
    no library at all -- which is the point. Role mapping in a relying party
    needs the *names* and nothing else; ``groups.read``, one line down the
    consent screen, is the different and much larger question of reading what
    is inside those libraries.
    """

    async def test_the_claim_is_absent_without_the_scope(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        tokens = await full_flow(client, session, scope="openid profile")

        assert "groups" not in claims_of(tokens["id_token"])

    async def test_it_names_the_groups_the_account_belongs_to(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_client(session)
        user_id = await make_account(client)
        await make_group(session, group_id=100, owner_id=user_id, name="Reading Group")
        await make_group(session, group_id=101, owner_id=user_id, name="Lab Notebook")

        tokens = await walk_flow(client, scope="openid groups")

        assert claims_of(tokens["id_token"])["groups"] == ["Reading Group", "Lab Notebook"]

    async def test_a_group_somebody_else_is_in_is_not_named(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """What gives the test above its teeth: it is membership, not a listing."""
        await make_client(session)
        user_id = await make_account(client)
        stranger = await make_user(session, user_id=user_id + 1, username="grace")
        await make_group(session, group_id=100, owner_id=user_id, name="Reading Group")
        await make_group(session, group_id=101, owner_id=stranger.id, name="Somebody Else's")

        tokens = await walk_flow(client, scope="openid groups")

        assert claims_of(tokens["id_token"])["groups"] == ["Reading Group"]

    async def test_an_account_in_no_group_is_told_so_rather_than_left_guessing(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """An empty list, not an absent claim.

        A relying party mapping roles has to tell "no groups" from "this server
        did not say", and an omitted claim is the second one.
        """
        tokens = await full_flow(client, session, scope="openid groups")

        assert claims_of(tokens["id_token"])["groups"] == []

    async def test_userinfo_says_the_same_thing(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_client(session)
        user_id = await make_account(client)
        await make_group(session, group_id=100, owner_id=user_id, name="Reading Group")

        tokens = await walk_flow(client, scope="openid groups")
        claims = (
            await client.get("/oauth/userinfo", headers=bearer(tokens["access_token"]))
        ).json()

        assert claims["groups"] == ["Reading Group"]

    async def test_userinfo_does_not_say_it_without_the_scope(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_client(session)
        user_id = await make_account(client)
        await make_group(session, group_id=100, owner_id=user_id, name="Reading Group")

        tokens = await walk_flow(client, scope="openid profile")
        claims = (
            await client.get("/oauth/userinfo", headers=bearer(tokens["access_token"]))
        ).json()

        assert "groups" not in claims

    async def test_it_reaches_no_group_library(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """The whole reason this is its own scope rather than part of groups.read."""
        await make_client(session)
        user_id = await make_account(client)
        library = await make_group(session, group_id=100, owner_id=user_id, name="Reading Group")

        tokens = await walk_flow(client, scope="openid groups")
        response = await client.get(
            f"/groups/{library.owner_id}/items", headers=bearer(tokens["access_token"])
        )

        assert response.status_code == 403

    async def test_groups_read_still_reaches_the_group_library(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """And the larger scope is unchanged by the smaller one existing."""
        await make_client(session, scopes="openid library.read groups.read")
        user_id = await make_account(client)
        library = await make_group(session, group_id=100, owner_id=user_id, name="Reading Group")

        tokens = await walk_flow(client, scope="openid library.read groups.read")
        response = await client.get(
            f"/groups/{library.owner_id}/items", headers=bearer(tokens["access_token"])
        )

        assert response.status_code == 200

    async def test_groups_read_alone_does_not_put_names_in_the_token(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """One scope, one thing. Reading the libraries is not being told the list."""
        await make_client(session, scopes="openid library.read groups.read")
        user_id = await make_account(client)
        await make_group(session, group_id=100, owner_id=user_id, name="Reading Group")

        tokens = await walk_flow(client, scope="openid library.read groups.read")

        assert "groups" not in claims_of(tokens["id_token"])

    async def test_the_scope_and_the_claim_are_advertised(self, client: httpx2.AsyncClient) -> None:
        document = (await client.get("/.well-known/openid-configuration")).json()

        assert "groups" in document["scopes_supported"]
        assert "groups" in document["claims_supported"]


async def hint_for(
    session: AsyncSession, *, subject: str, audience: str = "notebook", issuer: str = PUBLIC_URL
) -> str:
    """Sign an ID token by hand, for the hints a flow cannot produce.

    An expired one, one naming somebody else, one issued elsewhere. Signed with
    this server's own key, so what each test varies is the claim under test and
    not the signature.
    """
    key = await oauthserver.signing_key(session)
    return jws.sign(
        {
            "iss": issuer,
            "sub": subject,
            "aud": audience,
            "iat": 1000,
            "exp": 2000,
        },
        key.private_pem,
        key.kid,
    )


async def signed_in(client: httpx2.AsyncClient) -> bool:
    """Return whether the browser still holds a session."""
    return (await client.get("/web/auth/session")).status_code == 200


class TestRpInitiatedLogout:
    """Signing out of altero because an application asked, and only then.

    ``/oauth/logout`` is a navigation and therefore reachable from any page on
    the internet, which is why the ID token this server issued is *required*
    and its signature is checked. Without that, a hidden image on somebody
    else's site would sign people out of their library all day.
    """

    async def test_it_is_advertised(self, client: httpx2.AsyncClient) -> None:
        document = (await client.get("/.well-known/openid-configuration")).json()

        assert document["end_session_endpoint"] == f"{PUBLIC_URL}/oauth/logout"

    async def test_it_ends_the_browser_session(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        tokens = await full_flow(client, session, scope="openid")
        assert await signed_in(client)

        await client.get(
            "/oauth/logout",
            params={"id_token_hint": tokens["id_token"]},
            follow_redirects=False,
        )

        assert not await signed_in(client)

    async def test_it_returns_to_the_registered_address_carrying_the_state(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        tokens = await full_flow(client, session, scope="openid")

        response = await client.get(
            "/oauth/logout",
            params={
                "id_token_hint": tokens["id_token"],
                "post_logout_redirect_uri": SIGNED_OUT,
                "state": "opaque-state",
            },
            follow_redirects=False,
        )

        assert response.status_code == 303
        assert response.headers["location"].startswith(SIGNED_OUT)
        assert "state=opaque-state" in response.headers["location"]

    async def test_with_nowhere_to_go_it_lands_on_the_interface(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        tokens = await full_flow(client, session, scope="openid")

        response = await client.get(
            "/oauth/logout",
            params={"id_token_hint": tokens["id_token"]},
            follow_redirects=False,
        )

        assert response.status_code == 303
        assert response.headers["location"] == "/app/"

    async def test_post_works_as_well_as_get(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """RP-Initiated Logout 1.0 §2 allows either."""
        tokens = await full_flow(client, session, scope="openid")

        response = await client.post(
            "/oauth/logout",
            data={"id_token_hint": tokens["id_token"]},
            follow_redirects=False,
        )

        assert response.status_code == 303
        assert not await signed_in(client)

    async def test_an_unregistered_address_is_refused_and_not_redirected_to(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """The same rule as the authorization endpoint: never bounce off an unverified address."""
        tokens = await full_flow(client, session, scope="openid")

        response = await client.get(
            "/oauth/logout",
            params={
                "id_token_hint": tokens["id_token"],
                "post_logout_redirect_uri": "https://attacker.example/landed",
            },
            follow_redirects=False,
        )

        assert response.status_code == 400
        assert "location" not in response.headers

    async def test_a_forged_hint_signs_nobody_out(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        tokens = await full_flow(client, session, scope="openid")
        header, _, signature = tokens["id_token"].split(".")
        forged = (
            base64.urlsafe_b64encode(
                json.dumps({"iss": PUBLIC_URL, "sub": "1", "aud": "notebook"}).encode()
            )
            .decode()
            .rstrip("=")
        )

        response = await client.get(
            "/oauth/logout",
            params={"id_token_hint": f"{header}.{forged}.{signature}"},
            follow_redirects=False,
        )

        assert response.status_code == 400
        assert await signed_in(client)

    async def test_a_hint_signed_by_somebody_else_signs_nobody_out(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await full_flow(client, session, scope="openid")
        stranger = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem = stranger.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        ).decode("ascii")
        key = await oauthserver.signing_key(session)

        response = await client.get(
            "/oauth/logout",
            params={
                "id_token_hint": jws.sign(
                    {"iss": PUBLIC_URL, "sub": "1", "aud": "notebook"}, pem, key.kid
                )
            },
            follow_redirects=False,
        )

        assert response.status_code == 400
        assert await signed_in(client)

    async def test_without_a_hint_it_refuses_rather_than_signing_anybody_out(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """What keeps this from being a sign-out anybody can provoke."""
        await full_flow(client, session, scope="openid")

        response = await client.get("/oauth/logout", follow_redirects=False)

        assert response.status_code == 400
        assert await signed_in(client)

    async def test_an_expired_hint_is_still_a_hint(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """An ID token lives an hour; signing out happens whenever somebody says so."""
        await full_flow(client, session, scope="openid")
        user = await only_user(session)

        response = await client.get(
            "/oauth/logout",
            params={"id_token_hint": await hint_for(session, subject=str(user.id))},
            follow_redirects=False,
        )

        assert response.status_code == 303
        assert not await signed_in(client)

    async def test_a_hint_issued_elsewhere_is_refused(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await full_flow(client, session, scope="openid")
        user = await only_user(session)

        response = await client.get(
            "/oauth/logout",
            params={
                "id_token_hint": await hint_for(
                    session, subject=str(user.id), issuer="https://elsewhere.example"
                )
            },
            follow_redirects=False,
        )

        assert response.status_code == 400
        assert await signed_in(client)

    async def test_a_hint_for_an_unregistered_client_is_refused(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await full_flow(client, session, scope="openid")
        user = await only_user(session)

        response = await client.get(
            "/oauth/logout",
            params={
                "id_token_hint": await hint_for(session, subject=str(user.id), audience="invented")
            },
            follow_redirects=False,
        )

        assert response.status_code == 400
        assert await signed_in(client)

    async def test_it_does_not_sign_out_somebody_else(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """RP-Initiated Logout 1.0 §2: not the session, if it is not that subject's."""
        await full_flow(client, session, scope="openid")
        user = await only_user(session)

        response = await client.get(
            "/oauth/logout",
            params={
                "id_token_hint": await hint_for(session, subject=str(user.id + 1)),
                "post_logout_redirect_uri": SIGNED_OUT,
            },
            follow_redirects=False,
        )

        assert response.status_code == 303
        assert await signed_in(client)

    async def test_signing_out_of_the_browser_leaves_the_application_working(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """A session and a grant are different things, and this ends the session.

        Stopping the application is ``Settings -> Connected applications``, and
        `docs/oauth.md` says so rather than leaving somebody to find out.
        """
        tokens = await full_flow(client, session, scope="openid library.read")
        user_id = (await only_user(session)).id

        await client.get(
            "/oauth/logout",
            params={"id_token_hint": tokens["id_token"]},
            follow_redirects=False,
        )

        assert (
            await client.get(f"/users/{user_id}/items", headers=bearer(tokens["access_token"]))
        ).status_code == 200

    async def test_a_browser_that_was_never_signed_in_is_sent_on_its_way(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """Nothing to end is not a failure: the RP wants its landing page either way."""
        tokens = await full_flow(client, session, scope="openid")
        await client.post("/web/auth/logout", headers=csrf(client))

        response = await client.get(
            "/oauth/logout",
            params={
                "id_token_hint": tokens["id_token"],
                "post_logout_redirect_uri": SIGNED_OUT,
            },
            follow_redirects=False,
        )

        assert response.status_code == 303
        assert response.headers["location"].startswith(SIGNED_OUT)


class TestPostLogoutRedirectUrisAreRegistered:
    async def test_an_address_with_a_fragment_cannot_be_registered(
        self, session: AsyncSession
    ) -> None:
        with pytest.raises(InvalidInputError):
            await make_client(session, post_logout_redirect_uris=["https://app.example.com/#done"])

    async def test_plain_http_to_the_open_internet_cannot_be_registered(
        self, session: AsyncSession
    ) -> None:
        with pytest.raises(InvalidInputError):
            await make_client(session, post_logout_redirect_uris=["http://app.example.com/done"])

    async def test_a_client_may_register_none_at_all(self, session: AsyncSession) -> None:
        """Most applications have no landing page and only want the session ended."""
        registered, _ = await make_client(session, post_logout_redirect_uris=[])

        assert registered.post_logout_redirect_uris == ""


DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"


async def start_device(
    client: httpx2.AsyncClient,
    *,
    client_id: str = "notebook",
    scope: str = "openid library.read",
) -> httpx2.Response:
    return await client.post(
        "/oauth/device_authorization", data={"client_id": client_id, "scope": scope}
    )


async def poll_device(
    client: httpx2.AsyncClient, device_code: str, *, client_id: str = "notebook", **extra: str
) -> httpx2.Response:
    return await client.post(
        "/oauth/token",
        data={
            "grant_type": DEVICE_GRANT,
            "client_id": client_id,
            "device_code": device_code,
            **extra,
        },
    )


async def enter_code(client: httpx2.AsyncClient, user_code: str) -> httpx2.Response:
    return await client.post(
        "/web/oauth/device", json={"userCode": user_code}, headers=csrf(client)
    )


class TestTheDeviceGrant:
    """A machine with no browser, authorized at one somewhere else.

    RFC 8628. The device never handles the credential that authorizes it: it
    shows a code, somebody types that code into this server's own interface,
    and the same consent screen as every other application draws it. That reuse
    is the design -- a second consent screen would be a second place for the
    two to disagree about what is being granted.
    """

    async def test_a_client_must_be_registered_for_it(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """For a public client the redirect URI is what ties a consent to the
        application it names, and this grant has none: allowed for every
        client, anybody could start one under any client's name."""
        await make_client(session, device_grant=False)

        response = await start_device(client)

        assert response.status_code == 400
        assert response.json()["error"] == "unauthorized_client"

    async def test_the_consent_screen_is_told_a_device_asked(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_client(session)
        await make_account(client)
        started = (await start_device(client)).json()
        device = (await enter_code(client, started["user_code"])).json()["handle"]
        _, challenge = pkce()
        redirected = await authorize(client, challenge=challenge)
        browser = redirected.headers["location"].split("request=")[1]

        assert (await client.get(f"/web/oauth/pending/{device}")).json()["device"] is True
        assert (await client.get(f"/web/oauth/pending/{browser}")).json()["device"] is False

    async def test_approving_a_device_needs_fresh_proof(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        # Somebody at a borrowed browser could otherwise type in a code from
        # their own machine and walk off with weeks of access to the library.
        await make_client(session)
        await make_account(client)
        started = (await start_device(client)).json()
        handle = (await enter_code(client, started["user_code"])).json()["handle"]

        response = await client.post(
            f"/web/oauth/pending/{handle}", json={"approve": True}, headers=csrf(client)
        )

        assert response.status_code == 403
        polled = await poll_device(client, started["device_code"])
        assert polled.json()["error"] == "authorization_pending"

    async def test_it_is_advertised(self, client: httpx2.AsyncClient) -> None:
        document = (await client.get("/.well-known/openid-configuration")).json()

        assert (
            document["device_authorization_endpoint"] == f"{PUBLIC_URL}/oauth/device_authorization"
        )
        assert DEVICE_GRANT in document["grant_types_supported"]

    async def test_it_hands_out_a_code_and_says_where_to_type_it(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_client(session)

        started = (await start_device(client)).json()

        assert started["device_code"]
        assert started["user_code"]
        assert started["verification_uri"] == f"{PUBLIC_URL}/app/device"
        assert started["user_code"] in started["verification_uri_complete"]
        assert started["expires_in"] > 0
        assert started["interval"] > 0

    async def test_the_user_code_is_short_enough_to_read_out(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """Somebody is copying this off a screen, possibly across a room."""
        await make_client(session)

        started = (await start_device(client)).json()

        assert len(started["user_code"]) <= 12
        assert set(started["user_code"]) <= set(oauthserver.USER_CODE_ALPHABET + "-")

    async def test_two_devices_get_two_codes(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_client(session)

        first = (await start_device(client)).json()
        second = (await start_device(client)).json()

        assert first["user_code"] != second["user_code"]
        assert first["device_code"] != second["device_code"]

    async def test_polling_before_anybody_has_answered_says_so(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_client(session)
        started = (await start_device(client)).json()

        response = await poll_device(client, started["device_code"])

        assert response.status_code == 400
        assert response.json()["error"] == "authorization_pending"

    async def test_polling_faster_than_the_interval_is_told_to_slow_down(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """RFC 8628 §3.5. A device in a tight loop is told, not merely refused."""
        await make_client(session)
        started = (await start_device(client)).json()

        await poll_device(client, started["device_code"])
        response = await poll_device(client, started["device_code"])

        assert response.json()["error"] == "slow_down"

    async def test_approving_at_the_browser_produces_a_working_token(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_client(session)
        user_id = await make_account(client)
        started = (await start_device(client)).json()

        entered = await enter_code(client, started["user_code"])
        assert entered.status_code == 200, entered.text
        await grant(client, entered.json()["handle"])
        tokens = (await poll_device(client, started["device_code"])).json()

        assert tokens["scope"] == "openid library.read"
        assert "id_token" in tokens
        assert (
            await client.get(f"/users/{user_id}/items", headers=bearer(tokens["access_token"]))
        ).status_code == 200

    async def test_the_consent_screen_describes_what_the_device_asked_for(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_client(session)
        await make_account(client)
        started = (await start_device(client, scope="openid files.read library.read")).json()

        handle = (await enter_code(client, started["user_code"])).json()["handle"]
        described = (await client.get(f"/web/oauth/pending/{handle}")).json()

        assert described["name"] == "Notebook"
        assert described["scopes"] == ["openid", "library.read", "files.read"]

    async def test_a_device_code_is_spent_once(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_client(session)
        await make_account(client)
        started = (await start_device(client)).json()
        handle = (await enter_code(client, started["user_code"])).json()["handle"]
        await grant(client, handle)
        assert (await poll_device(client, started["device_code"])).status_code == 200

        again = await poll_device(client, started["device_code"])

        assert again.json()["error"] == "invalid_grant"

    async def test_refusing_at_the_browser_tells_the_device(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_client(session)
        await make_account(client)
        started = (await start_device(client)).json()
        handle = (await enter_code(client, started["user_code"])).json()["handle"]

        await grant(client, handle, approve=False)
        response = await poll_device(client, started["device_code"])

        assert response.json()["error"] == "access_denied"

    async def test_an_expired_device_code_says_expired_rather_than_pending(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """A device that polls forever should stop, and only this tells it to."""
        await make_client(session)
        started = (await start_device(client)).json()
        row = await session.scalar(select(OAuthDeviceCode))
        assert row is not None
        row.expires = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=1)
        await session.commit()

        response = await poll_device(client, started["device_code"])

        assert response.json()["error"] == "expired_token"

    async def test_an_unknown_device_code_is_refused(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_client(session)

        response = await poll_device(client, "invented")

        assert response.json()["error"] == "invalid_grant"

    async def test_another_client_cannot_spend_it(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_client(session)
        await make_client(session, client_id="other", redirect_uris=["https://other.example/cb"])
        await make_account(client)
        started = (await start_device(client)).json()
        handle = (await enter_code(client, started["user_code"])).json()["handle"]
        await grant(client, handle)

        response = await poll_device(client, started["device_code"], client_id="other")

        assert response.json()["error"] == "invalid_grant"

    async def test_a_confidential_client_still_presents_its_secret(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        _, secret = await make_client(session, confidential=True)
        assert secret is not None
        started = (await start_device(client)).json()

        assert (await poll_device(client, started["device_code"])).json()["error"] == (
            "invalid_client"
        )
        assert (await poll_device(client, started["device_code"], client_secret=secret)).json()[
            "error"
        ] == "authorization_pending"

    async def test_a_scope_the_client_is_not_registered_for_is_refused(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_client(session, scopes="openid library.read")

        response = await start_device(client, scope="openid library.read library.write")

        assert response.json()["error"] == "invalid_scope"

    async def test_a_disabled_client_cannot_start_one(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        registered, _ = await make_client(session)
        registered.disabled_at = datetime.now(UTC).replace(tzinfo=None)
        await session.commit()

        assert (await start_device(client)).json()["error"] == "invalid_client"

    async def test_the_code_is_read_however_it_was_typed(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """Case and the dash are decoration; somebody typing it should not have to know."""
        await make_client(session)
        await make_account(client)
        started = (await start_device(client)).json()

        entered = await enter_code(client, started["user_code"].lower().replace("-", " "))

        assert entered.status_code == 200

    async def test_an_unknown_user_code_is_not_found(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_client(session)
        await make_account(client)

        assert (await enter_code(client, "ZZZZ-ZZZZ")).status_code == 404

    async def test_an_expired_user_code_is_not_found(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_client(session)
        await make_account(client)
        started = (await start_device(client)).json()
        row = await session.scalar(select(OAuthDeviceCode))
        assert row is not None
        row.expires = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=1)
        await session.commit()

        assert (await enter_code(client, started["user_code"])).status_code == 404

    async def test_a_code_that_has_already_been_answered_is_not_found(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """Approving is a one-time act. A code still live afterwards is a second grant."""
        await make_client(session)
        await make_account(client)
        started = (await start_device(client)).json()
        handle = (await enter_code(client, started["user_code"])).json()["handle"]
        await grant(client, handle)

        assert (await enter_code(client, started["user_code"])).status_code == 404

    async def test_a_code_that_was_refused_is_not_found(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_client(session)
        await make_account(client)
        started = (await start_device(client)).json()
        handle = (await enter_code(client, started["user_code"])).json()["handle"]
        await grant(client, handle, approve=False)

        assert (await enter_code(client, started["user_code"])).status_code == 404

    async def test_approving_after_the_device_has_given_up_is_refused(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """The consent screen outlives the device code, so it has to check."""
        await make_client(session)
        await make_account(client)
        started = (await start_device(client)).json()
        handle = (await enter_code(client, started["user_code"])).json()["handle"]
        row = await session.scalar(select(OAuthDeviceCode))
        assert row is not None
        row.expires = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=1)
        await session.commit()

        response = await client.post(
            f"/web/oauth/pending/{handle}",
            json={"approve": True, "currentPassword": PASSWORD},
            headers=csrf(client),
        )

        assert response.status_code == 404

    async def test_entering_a_code_takes_a_cookie(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """It is consent, so it happens where consent happens: signed in, under /web."""
        await make_client(session)
        started = (await start_device(client)).json()

        assert (await enter_code(client, started["user_code"])).status_code == 401

    async def test_entering_a_code_takes_the_csrf_token(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_client(session)
        await make_account(client)
        started = (await start_device(client)).json()

        response = await client.post("/web/oauth/device", json={"userCode": started["user_code"]})

        assert response.status_code == 403

    async def test_the_device_never_sees_a_redirect_uri(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """What makes this flow worth having: no browser on the device, so no address.

        PKCE has nothing to bind to here either -- there is no authorization
        code travelling through a browser -- and the device code takes its place
        as the secret only the device holds.
        """
        await make_client(session)
        started = (await start_device(client)).json()

        assert "redirect_uri" not in started
        assert "code_challenge" not in started

    async def test_expired_device_codes_are_swept(
        self, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await make_client(session)
        await start_device(client)
        row = await session.scalar(select(OAuthDeviceCode))
        assert row is not None
        row.expires = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=1)
        await session.commit()

        await oauthserver.prune(session)

        assert await session.scalar(select(OAuthDeviceCode)) is None
