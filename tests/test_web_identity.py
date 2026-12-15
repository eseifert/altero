"""Signing in against a directory, over HTTP, with a directory that answers.

The directory is an `httpx2.MockTransport` standing in for a real one, so the
whole exchange runs -- discovery, the redirect, the code, the token endpoint,
UserInfo -- and only the socket is fake.

The last class is the one that matters most: whatever federation adds, a
browser session must still be refused by the v3 API, and an API key must still
be the only thing that reaches it.
"""

import base64
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx2
import pytest
from fastapi import FastAPI
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from altero.models import ApiKey, AuthRequest, IdentityProvider, User, WebSession
from altero.settings import Settings
from tests.test_web_link import start_session
from tests.test_web_routes import PASSWORD, csrf_headers, register

ISSUER = "https://sso.example.org"
SUBJECT = "8f14e45f"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.sqlite'}",
        storage_path=tmp_path / "storage",
        public_url="http://testserver",
    )


@pytest.mark.parametrize("kind", ["oidc", "saml"])
async def test_sso_without_a_public_url_refuses_to_issue_a_request(
    app: FastAPI,
    client: httpx2.AsyncClient,
    session: AsyncSession,
    directory: Directory,
    kind: str,
) -> None:
    await register(client)
    created = await add_provider(
        client, kind=kind, ssoUrl="https://idp.example.org/sso", certificates="fixture-certificate"
    )
    assert created.status_code == 201
    app.state.settings = app.state.settings.model_copy(update={"public_url": ""})

    response = await client.get("/web/auth/sso/campus/start", headers={"Host": "attacker.example"})

    assert response.status_code == 400
    assert "ALTERO_PUBLIC_URL" in response.text
    assert await session.scalar(select(AuthRequest)) is None


async def test_error_redirects_do_not_use_a_request_host(
    app: FastAPI, client: httpx2.AsyncClient
) -> None:
    app.state.settings = app.state.settings.model_copy(update={"public_url": ""})
    response = await client.get("/web/auth/sso/unknown/start", headers={"Host": "attacker.example"})
    assert response.status_code == 303
    assert response.headers["location"] == "/app/sign-in?error=unknown-provider"


async def test_a_provider_cannot_be_saved_without_a_public_url(
    app: FastAPI, client: httpx2.AsyncClient, session: AsyncSession, directory: Directory
) -> None:
    await register(client)
    app.state.settings = app.state.settings.model_copy(update={"public_url": ""})

    response = await add_provider(client)

    assert response.status_code == 400
    assert "ALTERO_PUBLIC_URL" in response.text
    assert await session.scalar(select(IdentityProvider)) is None


@pytest.mark.parametrize("kind", ["oidc", "saml"])
async def test_sso_protocol_urls_ignore_a_forged_host(
    client: httpx2.AsyncClient, directory: Directory, kind: str
) -> None:
    from tests.test_saml import authn_request

    await register(client)
    created = await add_provider(
        client, kind=kind, ssoUrl="https://idp.example.org/sso", certificates="fixture-certificate"
    )
    assert created.status_code == 201
    response = await client.get(
        "/web/auth/sso/campus/start",
        headers={"Host": "attacker.example", "X-Forwarded-Host": "attacker.example"},
    )

    assert response.status_code == 303
    if kind == "oidc":
        query = parse_qs(urlparse(response.headers["location"]).query)
        assert query["redirect_uri"] == ["http://testserver/web/auth/sso/campus/callback"]
    else:
        document = authn_request(response.headers["location"])
        assert (
            'AssertionConsumerServiceURL="http://testserver/web/auth/saml/campus/acs"' in document
        )
        assert ">http://testserver<" in document
        assert "attacker.example" not in document


class Directory:
    """A stand-in for somebody else's identity provider."""

    def __init__(self) -> None:
        self.claims: dict = {
            "sub": SUBJECT,
            "preferred_username": "grace",
            "name": "Grace Hopper",
            "email": "grace@sso.example.org",
        }
        self.userinfo_claims: dict = {}
        self.nonce = ""
        self.exchanges: list[dict] = []
        self.discovery_calls = 0

    def token_for(self, nonce: str) -> str:
        now = datetime.now(UTC)
        payload = {
            "iss": ISSUER,
            "aud": "altero",
            "nonce": nonce,
            "exp": int((now + timedelta(minutes=5)).timestamp()),
            "iat": int(now.timestamp()),
            # Signed in just now, as a directory asked to authenticate again
            # reports; a test about one that did not overrides it.
            "auth_time": int(now.timestamp()),
            **self.claims,
        }

        def segment(value: dict) -> str:
            return base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip("=")

        return f"{segment({'alg': 'RS256'})}.{segment(payload)}.signature-never-read"

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        path = urlparse(str(request.url)).path

        if path == "/.well-known/openid-configuration":
            self.discovery_calls += 1
            return httpx2.Response(
                200,
                json={
                    "issuer": ISSUER,
                    "authorization_endpoint": f"{ISSUER}/authorize",
                    "token_endpoint": f"{ISSUER}/token",
                    "userinfo_endpoint": f"{ISSUER}/userinfo",
                },
            )

        if path == "/token":
            form = parse_qs(request.content.decode())
            self.exchanges.append({name: value[0] for name, value in form.items()})
            return httpx2.Response(
                200,
                json={
                    "access_token": "an-access-token",
                    "token_type": "Bearer",
                    "id_token": self.token_for(self.nonce),
                },
            )

        if path == "/userinfo":
            return httpx2.Response(200, json={"sub": SUBJECT, **self.userinfo_claims})

        return httpx2.Response(404)


@pytest.fixture
def directory(app: FastAPI) -> Directory:
    """Point the application's outbound client at the stand-in."""
    fake = Directory()
    app.state.http_client = httpx2.AsyncClient(transport=httpx2.MockTransport(fake.handle))
    return fake


async def add_provider(client: httpx2.AsyncClient, **overrides: object) -> httpx2.Response:
    body: dict = {
        "slug": "campus",
        "kind": "oidc",
        "displayName": "Campus",
        "issuer": ISSUER,
        "clientId": "altero",
        "clientSecret": "s3cret",
        "createAccounts": True,
        "currentPassword": PASSWORD,
    }
    body.update(overrides)
    return await client.post("/web/admin/providers", json=body, headers=csrf_headers(client))


async def follow(
    client: httpx2.AsyncClient, directory: Directory, session: AsyncSession
) -> httpx2.Response:
    """Start a sign-in, play the directory's part, and come back."""
    started = await client.get("/web/auth/sso/campus/start")
    parameters = parse_qs(urlparse(destination(started)).query)
    state = parameters["state"][0]
    directory.nonce = parameters["nonce"][0]
    return await client.get(f"/web/auth/sso/campus/callback?code=an-auth-code&state={state}")


class TestConfiguringOne:
    async def test_an_administrator_can_add_one(
        self, client: httpx2.AsyncClient, directory: Directory
    ) -> None:
        await register(client)

        response = await add_provider(client)

        assert response.status_code == 201
        assert response.json()["warning"] is None

    async def test_discovery_runs_when_it_is_added(
        self, client: httpx2.AsyncClient, directory: Directory
    ) -> None:
        await register(client)

        body = (await add_provider(client)).json()

        assert directory.discovery_calls == 1
        assert body["provider"]["authorizationEndpoint"] == f"{ISSUER}/authorize"

    async def test_the_client_secret_is_never_returned(
        self, client: httpx2.AsyncClient, directory: Directory
    ) -> None:
        """A signed-in tab must not be a way of reading back a credential the
        instance holds for somebody else's directory."""
        await register(client)

        body = (await add_provider(client)).json()

        assert "s3cret" not in json.dumps(body)
        assert body["provider"]["hasClientSecret"] is True

    async def test_the_callback_to_configure_at_the_directory_is_shown(
        self, client: httpx2.AsyncClient, directory: Directory
    ) -> None:
        """The single most likely thing to be misconfigured."""
        await register(client)

        body = (await add_provider(client)).json()

        assert body["provider"]["redirectUri"].endswith("/web/auth/sso/campus/callback")

    async def test_an_unreachable_directory_does_not_lose_what_was_typed(
        self, client: httpx2.AsyncClient, directory: Directory
    ) -> None:
        await register(client)

        response = await add_provider(client, slug="broken", issuer="https://nowhere.example")

        assert response.status_code == 201
        assert response.json()["warning"] is not None

    async def test_it_takes_the_administrators_own_proof(
        self, client: httpx2.AsyncClient, directory: Directory
    ) -> None:
        await register(client)

        response = await client.post(
            "/web/admin/providers",
            json={"slug": "campus", "issuer": ISSUER, "clientId": "altero"},
            headers=csrf_headers(client),
        )

        assert response.status_code == 403

    async def test_an_ordinary_account_cannot_see_them(
        self, client: httpx2.AsyncClient, session: AsyncSession, directory: Directory
    ) -> None:
        from altero.services import admin, webauth, websessions

        await register(client)
        await add_provider(client)
        plain = await admin.create_user(session, username="grace")
        await webauth.set_password(session, plain, PASSWORD)
        token, _ = await websessions.create(session, plain)
        client.cookies.delete("altero_session")
        client.cookies.set("altero_session", token)

        assert (await client.get("/web/admin/providers")).status_code == 403


class TestTheSignInPageIsToldAboutThem:
    async def test_an_enabled_provider_is_offered(
        self, client: httpx2.AsyncClient, directory: Directory
    ) -> None:
        await register(client)
        await add_provider(client)
        client.cookies.clear()

        body = (await client.get("/web/config")).json()

        assert body["providers"] == [{"slug": "campus", "kind": "oidc", "displayName": "Campus"}]

    async def test_nothing_about_how_it_is_configured_is_disclosed(
        self, client: httpx2.AsyncClient, directory: Directory
    ) -> None:
        """This answers to anybody who loads the page."""
        await register(client)
        await add_provider(client)
        client.cookies.clear()

        body = json.dumps((await client.get("/web/config")).json())

        assert "s3cret" not in body
        assert ISSUER not in body

    async def test_a_disabled_one_is_not_offered(
        self, client: httpx2.AsyncClient, directory: Directory
    ) -> None:
        await register(client)
        await add_provider(client)
        await client.patch(
            "/web/admin/providers/campus",
            json={"enabled": False, "currentPassword": PASSWORD},
            headers=csrf_headers(client),
        )

        assert (await client.get("/web/config")).json()["providers"] == []


class TestSigningIn:
    async def test_starting_sends_the_browser_to_the_directory(
        self, client: httpx2.AsyncClient, directory: Directory
    ) -> None:
        await register(client)
        await add_provider(client)
        client.cookies.clear()

        response = await client.get("/web/auth/sso/campus/start")

        assert response.status_code == 303
        assert response.headers["location"].startswith(f"{ISSUER}/authorize?")

    async def test_the_request_is_recorded_so_a_second_worker_could_finish_it(
        self, client: httpx2.AsyncClient, session: AsyncSession, directory: Directory
    ) -> None:
        """In the database rather than in memory, unlike the streaming broker."""
        await register(client)
        await add_provider(client)

        await client.get("/web/auth/sso/campus/start")

        assert await session.scalar(select(AuthRequest)) is not None

    async def test_a_full_sign_in_makes_an_account_and_a_session(
        self, client: httpx2.AsyncClient, session: AsyncSession, directory: Directory
    ) -> None:
        await register(client)
        await add_provider(client)
        client.cookies.clear()

        response = await follow(client, directory, session)

        assert response.status_code == 303
        assert response.headers["location"].endswith("/app/library")
        assert (await client.get("/web/auth/session")).json()["user"]["username"] == "grace"

    async def test_the_code_is_exchanged_with_pkce_and_the_secret(
        self, client: httpx2.AsyncClient, session: AsyncSession, directory: Directory
    ) -> None:
        await register(client)
        await add_provider(client)
        client.cookies.clear()

        await follow(client, directory, session)

        exchange = directory.exchanges[-1]
        assert exchange["grant_type"] == "authorization_code"
        assert exchange["client_secret"] == "s3cret"
        assert exchange["code_verifier"]

    async def test_signing_in_twice_lands_on_the_same_account(
        self, client: httpx2.AsyncClient, session: AsyncSession, directory: Directory
    ) -> None:
        await register(client)
        await add_provider(client)
        client.cookies.clear()
        await follow(client, directory, session)
        first = (await client.get("/web/auth/session")).json()["user"]["id"]
        await client.post("/web/auth/logout", headers=csrf_headers(client))

        await follow(client, directory, session)

        assert (await client.get("/web/auth/session")).json()["user"]["id"] == first

    async def test_a_claim_only_userinfo_carries_is_seen(
        self, client: httpx2.AsyncClient, session: AsyncSession, directory: Directory
    ) -> None:
        """Directories keep the token small and put the rest there, and the
        required claim is frequently one of them."""
        await register(client)
        await add_provider(client, requiredClaim="groups", requiredValue="zotero")
        directory.userinfo_claims = {"groups": ["zotero"]}
        client.cookies.clear()

        response = await follow(client, directory, session)

        assert response.headers["location"].endswith("/app/library")

    async def test_losing_the_required_claim_refuses_the_sign_in(
        self, client: httpx2.AsyncClient, session: AsyncSession, directory: Directory
    ) -> None:
        await register(client)
        await add_provider(client, requiredClaim="groups", requiredValue="zotero")
        directory.userinfo_claims = {"groups": ["alumni"]}
        client.cookies.clear()

        response = await follow(client, directory, session)

        assert "error=not-permitted" in response.headers["location"]
        assert (await client.get("/web/auth/session")).status_code == 401


class TestTheCallbackRefusesWhatItShould:
    @pytest.mark.parametrize("other_cookie", [False, True])
    async def test_a_response_cannot_sign_in_a_different_browser(
        self, client: httpx2.AsyncClient, directory: Directory, other_cookie: bool
    ) -> None:
        await register(client)
        await add_provider(client)
        client.cookies.clear()
        started = await client.get("/web/auth/sso/campus/start")
        parameters = parse_qs(urlparse(destination(started)).query)
        directory.nonce = parameters["nonce"][0]
        original = httpx2.Cookies(client.cookies)
        client.cookies.clear()
        if other_cookie:
            await client.get("/web/auth/sso/campus/start")
        response = await client.get(
            "/web/auth/sso/campus/callback",
            params={"state": parameters["state"][0], "code": "attacker-code"},
        )
        assert "error=expired" in response.headers["location"]
        assert (await client.get("/web/auth/session")).status_code == 401
        assert directory.exchanges == []
        # An unrelated browser cannot spend the original browser's request.
        client.cookies = original
        completed = await client.get(
            "/web/auth/sso/campus/callback",
            params={"state": parameters["state"][0], "code": "original-code"},
        )
        assert completed.headers["location"].endswith("/app/library")

    async def test_a_state_that_was_never_issued(
        self, client: httpx2.AsyncClient, directory: Directory
    ) -> None:
        await register(client)
        await add_provider(client)
        client.cookies.clear()

        response = await client.get("/web/auth/sso/campus/callback?code=x&state=never-issued-here")

        assert "error=expired" in response.headers["location"]
        assert (await client.get("/web/auth/session")).status_code == 401

    async def test_a_state_used_twice(
        self, client: httpx2.AsyncClient, session: AsyncSession, directory: Directory
    ) -> None:
        """The row is spent as it is read, so a replayed code finds nothing."""
        await register(client)
        await add_provider(client)
        client.cookies.clear()
        started = await client.get("/web/auth/sso/campus/start")
        parameters = parse_qs(urlparse(destination(started)).query)
        state = parameters["state"][0]
        directory.nonce = parameters["nonce"][0]
        await client.get(f"/web/auth/sso/campus/callback?code=a&state={state}")
        await client.post("/web/auth/logout", headers=csrf_headers(client))

        again = await client.get(f"/web/auth/sso/campus/callback?code=a&state={state}")

        assert "error=expired" in again.headers["location"]

    async def test_a_token_answering_a_different_request(
        self, client: httpx2.AsyncClient, session: AsyncSession, directory: Directory
    ) -> None:
        """The nonce is what pins the token to this sign-in."""
        await register(client)
        await add_provider(client)
        client.cookies.clear()
        started = await client.get("/web/auth/sso/campus/start")
        state = parse_qs(urlparse(destination(started)).query)["state"][0]
        directory.nonce = "the-nonce-from-somebody-elses-sign-in"

        response = await client.get(f"/web/auth/sso/campus/callback?code=a&state={state}")

        assert "error=refused" in response.headers["location"]
        assert (await client.get("/web/auth/session")).status_code == 401

    async def test_the_directory_refusing(
        self, client: httpx2.AsyncClient, directory: Directory
    ) -> None:
        await register(client)
        await add_provider(client)
        client.cookies.clear()

        response = await client.get("/web/auth/sso/campus/callback?error=access_denied")

        assert "error=refused" in response.headers["location"]

    async def test_an_unknown_provider(self, client: httpx2.AsyncClient) -> None:
        await register(client)

        response = await client.get("/web/auth/sso/nowhere/start")

        assert "error=unknown-provider" in response.headers["location"]


class TestAnAccountsOwnConnections:
    async def test_a_signed_in_account_can_attach_one(
        self, client: httpx2.AsyncClient, session: AsyncSession, directory: Directory
    ) -> None:
        """The supported path for an instance that had accounts before a directory."""
        await register(client)
        await add_provider(client, createAccounts=False)

        started = await begin(client, "link")
        parameters = parse_qs(urlparse(destination(started)).query)
        directory.nonce = parameters["nonce"][0]
        await client.get(f"/web/auth/sso/campus/callback?code=a&state={parameters['state'][0]}")

        body = (await client.get("/web/account/identities")).json()
        assert len(body["identities"]) == 1
        assert body["identities"][0]["provider"] == "campus"

    async def test_attaching_one_needs_a_fresh_proof(
        self, client: httpx2.AsyncClient, session: AsyncSession, directory: Directory
    ) -> None:
        """A connected directory account is a way in that outlives a password
        change, so a borrowed signed-in browser must not be able to add one."""
        await register(client)
        await add_provider(client, createAccounts=False)
        await session.execute(update(WebSession).values(reauthenticated=None))
        await session.commit()

        refused = await begin(client, "link")
        assert refused.status_code == 403
        assert refused.json()["message"] == "This needs your password"

        wrong = await client.post(
            "/web/account/proof", json={"currentPassword": "wrong"}, headers=csrf_headers(client)
        )
        assert wrong.status_code == 403
        proved = await client.post(
            "/web/account/proof", json={"currentPassword": PASSWORD}, headers=csrf_headers(client)
        )
        assert proved.status_code == 204
        started = await begin(client, "link")
        assert started.status_code == 200
        assert started.json()["redirect"].startswith("https://")

    async def test_attaching_one_is_not_itself_a_proof(
        self, client: httpx2.AsyncClient, session: AsyncSession, directory: Directory
    ) -> None:
        """Signing in somewhere as somebody says nothing about who holds this
        account, so it must not open the operations that ask for proof."""
        await register(client)
        await add_provider(client, createAccounts=False)
        started = await begin(client, "link")
        stale = datetime.now(UTC).replace(tzinfo=None) - timedelta(hours=1)
        await session.execute(update(WebSession).values(reauthenticated=stale))
        await session.commit()
        parameters = parse_qs(urlparse(destination(started)).query)
        directory.nonce = parameters["nonce"][0]
        await client.get(f"/web/auth/sso/campus/callback?code=a&state={parameters['state'][0]}")
        assert len((await client.get("/web/account/identities")).json()["identities"]) == 1

        response = await client.post(
            "/web/account/password",
            json={"newPassword": "another long passphrase"},
            headers=csrf_headers(client),
        )

        assert response.status_code == 403
        assert response.json()["message"] == "This needs your password"

    async def test_linking_asks_the_directory_to_authenticate_again(
        self, client: httpx2.AsyncClient, directory: Directory
    ) -> None:
        await register(client)
        await add_provider(client)

        started = await begin(client, "reauth")

        assert parse_qs(urlparse(destination(started)).query)["prompt"] == ["login"]

    async def test_a_stranger_cannot_start_a_link(
        self, client: httpx2.AsyncClient, directory: Directory
    ) -> None:
        await register(client)
        await add_provider(client)
        client.cookies.clear()

        response = await begin(client, "link")

        assert response.status_code == 401

    async def test_another_site_cannot_start_a_link(
        self, client: httpx2.AsyncClient, session: AsyncSession, directory: Directory
    ) -> None:
        """A navigation is something any site can send a browser on. One that
        started a link would attach whatever directory account the browser is
        signed in to there -- perhaps somebody else's -- to this account."""
        await register(client)
        await add_provider(client, createAccounts=False)

        navigated = await client.get("/web/auth/sso/campus/start?purpose=link")
        forged = await client.post("/web/auth/sso/campus/start", json={"purpose": "link"})

        assert navigated.status_code == 400
        assert forged.status_code == 403
        assert list(await session.scalars(select(AuthRequest))) == []

    async def test_it_can_be_detached(
        self, client: httpx2.AsyncClient, session: AsyncSession, directory: Directory
    ) -> None:
        await register(client)
        await add_provider(client, createAccounts=False)
        started = await begin(client, "link")
        parameters = parse_qs(urlparse(destination(started)).query)
        directory.nonce = parameters["nonce"][0]
        await client.get(f"/web/auth/sso/campus/callback?code=a&state={parameters['state'][0]}")
        identity = (await client.get("/web/account/identities")).json()["identities"][0]

        removed = await client.request(
            "DELETE",
            f"/web/account/identities/{identity['id']}",
            headers=csrf_headers(client),
        )

        assert removed.status_code == 204
        assert (await client.get("/web/account/identities")).json()["identities"] == []


async def begin(
    client: httpx2.AsyncClient, purpose: str, next_path: str | None = None
) -> httpx2.Response:
    """Start attaching an identity or proving this browser, as the interface does."""
    body = {"purpose": purpose} | ({"next": next_path} if next_path else {})
    return await client.post("/web/auth/sso/campus/start", json=body, headers=csrf_headers(client))


def destination(started: httpx2.Response) -> str:
    """Return where a started request sends the browser, by either route."""
    if started.status_code == 200:
        return started.json()["redirect"]
    return started.headers["location"]


async def reauthenticate(
    client: httpx2.AsyncClient, directory: Directory, next_path: str = "/library"
) -> httpx2.Response:
    """Go back through the directory to prove this browser again."""
    started = await begin(client, "reauth", next_path)
    parameters = parse_qs(urlparse(destination(started)).query)
    directory.nonce = parameters["nonce"][0]
    return await client.get(f"/web/auth/sso/campus/callback?code=a&state={parameters['state'][0]}")


async def signed_in_through_the_directory(
    client: httpx2.AsyncClient, directory: Directory, session: AsyncSession
) -> None:
    """Leave the client signed in as an account the directory created, which
    has never had a password."""
    await register(client)
    await add_provider(client)
    client.cookies.clear()
    await follow(client, directory, session)


class TestWhatABrowserCanProveItselfWith:
    """`/web/account/proof`, which tells a confirmation screen what to offer."""

    async def test_an_account_with_a_password_is_asked_for_it(
        self, client: httpx2.AsyncClient
    ) -> None:
        await register(client)

        body = (await client.get("/web/account/proof")).json()

        assert body == {"password": True, "fresh": False, "providers": []}

    async def test_an_account_the_directory_made_is_offered_the_directory(
        self, client: httpx2.AsyncClient, session: AsyncSession, directory: Directory
    ) -> None:
        await signed_in_through_the_directory(client, directory, session)

        body = (await client.get("/web/account/proof")).json()

        assert body == {
            "password": False,
            "fresh": False,
            "providers": [{"slug": "campus", "displayName": "Campus"}],
        }

    async def test_going_back_through_the_directory_makes_it_fresh(
        self, client: httpx2.AsyncClient, session: AsyncSession, directory: Directory
    ) -> None:
        await signed_in_through_the_directory(client, directory, session)

        await reauthenticate(client, directory)

        assert (await client.get("/web/account/proof")).json()["fresh"] is True

    @pytest.mark.parametrize(("auth_time", "fresh"), [("an hour ago", False), ("missing", True)])
    async def test_a_directory_answering_from_an_old_session_is_no_proof(
        self,
        client: httpx2.AsyncClient,
        session: AsyncSession,
        directory: Directory,
        auth_time: str,
        fresh: bool,
    ) -> None:
        """Asked to authenticate again, a directory that answered from the
        session it already had proves nothing about who holds this browser.
        One that does not say when is taken at its word, as many do not."""
        await signed_in_through_the_directory(client, directory, session)
        hour_ago = int((datetime.now(UTC) - timedelta(hours=1)).timestamp())
        directory.claims["auth_time"] = hour_ago if auth_time == "an hour ago" else None

        await reauthenticate(client, directory)

        assert (await client.get("/web/account/proof")).json()["fresh"] is fresh

    async def test_re_authentication_asks_for_the_time_of_it(
        self, client: httpx2.AsyncClient, directory: Directory
    ) -> None:
        """With max_age the provider must report auth_time."""
        await register(client)
        await add_provider(client)

        started = await begin(client, "reauth")

        assert parse_qs(urlparse(destination(started)).query)["max_age"] == ["0"]

    async def test_a_directory_the_account_is_not_connected_to_is_not_offered(
        self, client: httpx2.AsyncClient, directory: Directory
    ) -> None:
        """Re-authenticating there would only end at "not yours"."""
        await register(client)
        await add_provider(client)

        assert (await client.get("/web/account/proof")).json()["providers"] == []

    async def test_a_disabled_directory_is_not_offered(
        self, client: httpx2.AsyncClient, session: AsyncSession, directory: Directory
    ) -> None:
        await signed_in_through_the_directory(client, directory, session)
        provider = await session.scalar(select(IdentityProvider))
        assert provider is not None
        provider.enabled = False
        await session.commit()

        assert (await client.get("/web/account/proof")).json()["providers"] == []

    async def test_it_needs_a_session(self, client: httpx2.AsyncClient) -> None:
        assert (await client.get("/web/account/proof")).status_code == 401


class TestReauthenticatingThroughSaml:
    async def test_the_directory_is_made_to_ask_again(self, client: httpx2.AsyncClient) -> None:
        """Without ForceAuthn a SAML directory answers from its own session,
        and the trip proves no more than the sign-in it followed."""
        from tests.test_saml import CERTIFICATE, authn_request

        await register(client)
        await add_provider(
            client,
            kind="saml",
            issuer=None,
            clientId=None,
            clientSecret=None,
            idpEntityId="https://idp.example.org",
            ssoUrl="https://idp.example.org/saml",
            certificates=CERTIFICATE,
        )

        reauth = await begin(client, "reauth")
        login = await client.get("/web/auth/sso/campus/start")

        assert 'ForceAuthn="true"' in authn_request(destination(reauth))
        assert "ForceAuthn" not in authn_request(login.headers["location"])


class TestAnAccountWithNoPasswordConnectsZotero:
    """The desktop client's sign-in, for an account the directory created.

    Discussion #18: the Connect page asked for a password the account never
    had, and signing in again did not help.
    """

    async def test_signing_in_again_is_not_proof(
        self, client: httpx2.AsyncClient, session: AsyncSession, directory: Directory
    ) -> None:
        """An ordinary sign-in can be answered from the directory's own session
        without asking anybody anything, so it does not stand in for proof."""
        await signed_in_through_the_directory(client, directory, session)
        token = await start_session(client)

        response = await client.post(
            "/web/link/approve", json={"token": token}, headers=csrf_headers(client)
        )

        assert response.status_code == 403
        assert (await client.get(f"/keys/sessions/{token}")).json()["status"] == "pending"

    async def test_going_back_through_the_directory_returns_to_the_request(
        self, client: httpx2.AsyncClient, session: AsyncSession, directory: Directory
    ) -> None:
        await signed_in_through_the_directory(client, directory, session)
        await start_session(client)

        response = await reauthenticate(client, directory, "/link")

        # Back to the page, which kept the token in the tab rather than in the
        # address it returns to.
        assert response.headers["location"].endswith("/app/link")

    async def test_it_is_approved_after_going_back_through_the_directory(
        self, client: httpx2.AsyncClient, session: AsyncSession, directory: Directory
    ) -> None:
        await signed_in_through_the_directory(client, directory, session)
        token = await start_session(client)
        await reauthenticate(client, directory, "/link")

        approved = await client.post(
            "/web/link/approve", json={"token": token}, headers=csrf_headers(client)
        )

        assert approved.status_code == 204
        polled = (await client.get(f"/keys/sessions/{token}")).json()
        assert polled["status"] == "completed"
        assert polled["username"] == "grace"


class TestTheV3ApiIsStillUntouched:
    """Whatever federation adds, a cookie must not reach the sync protocol."""

    async def test_a_federated_session_does_not_authenticate_a_v3_request(
        self, client: httpx2.AsyncClient, session: AsyncSession, directory: Directory
    ) -> None:
        await register(client)
        await add_provider(client)
        client.cookies.clear()
        await follow(client, directory, session)
        user = await session.scalar(select(User).where(User.username == "grace"))
        assert user is not None

        response = await client.get(f"/users/{user.id}/items")

        assert response.status_code in (401, 403)

    async def test_no_api_key_is_issued_by_signing_in(
        self, client: httpx2.AsyncClient, session: AsyncSession, directory: Directory
    ) -> None:
        """A desktop client still gets its key the way it always did, from a
        signed-in browser -- federation does not hand one out."""
        await register(client)
        await add_provider(client)
        client.cookies.clear()
        await follow(client, directory, session)

        assert list(await session.scalars(select(ApiKey))) == []

    async def test_the_callback_does_not_take_a_csrf_token(
        self, client: httpx2.AsyncClient, session: AsyncSession, directory: Directory
    ) -> None:
        """It arrives by navigation from the directory, so there is no header to
        send; the state row is what makes it genuine."""
        await register(client)
        await add_provider(client)
        client.cookies.clear()
        client.cookies.clear()

        response = await follow(client, directory, session)

        assert response.status_code == 303


@pytest.mark.parametrize("source", ["token", "userinfo"])
async def test_trusted_oidc_email_is_confirmed_on_sign_in(
    client: httpx2.AsyncClient, directory: Directory, session: AsyncSession, source: str
) -> None:
    await register(client)
    response = await add_provider(client, trustEmailVerified=True)
    assert response.status_code == 201
    if source == "token":
        directory.claims["email_verified"] = True
    else:
        directory.userinfo_claims = {"email": directory.claims["email"], "email_verified": True}
    await client.post("/web/auth/logout", headers=csrf_headers(client))
    response = await follow(client, directory, session)
    assert response.status_code == 303
    user = await session.scalar(select(User).where(User.username == "grace"))
    assert user is not None
    assert user.email_verified is not None
    assert (await client.get("/web/auth/session")).json()["user"]["emailVerified"] is True


@pytest.mark.parametrize("token_email", ["grace@sso.example.org", None])
async def test_verification_cannot_be_combined_with_another_sources_email(
    client: httpx2.AsyncClient, directory: Directory, session: AsyncSession, token_email: str | None
) -> None:
    await register(client)
    await add_provider(client, trustEmailVerified=True)
    if token_email:
        directory.userinfo_claims = {"email": "other@example.org", "email_verified": True}
    else:
        directory.claims.pop("email")
        directory.claims["email_verified"] = True
        directory.userinfo_claims = {"email": "other@example.org"}
    client.cookies.clear()
    await follow(client, directory, session)
    user = await session.scalar(select(User).where(User.username == "grace"))
    assert user is not None
    assert user.email_verified is None


async def test_email_verification_trust_is_off_by_default_and_can_be_changed(
    client: httpx2.AsyncClient, directory: Directory
) -> None:
    await register(client)
    created = await add_provider(client)
    assert created.json()["provider"]["trustEmailVerified"] is False
    updated = await client.patch(
        "/web/admin/providers/campus",
        json={"trustEmailVerified": True, "currentPassword": PASSWORD},
        headers=csrf_headers(client),
    )
    assert updated.status_code == 200
    assert updated.json()["provider"]["trustEmailVerified"] is True
    providers = (await client.get("/web/admin/providers")).json()["providers"]
    assert providers[0]["trustEmailVerified"] is True
