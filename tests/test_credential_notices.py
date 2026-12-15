"""Telling an account's owner about every lasting way into it.

A passkey, an API key, a linked desktop client and an approved application all
keep working after the browser that made them signs out -- and after the
password is changed. Whoever borrowed a signed-in browser for five minutes
could otherwise leave with one and nobody would hear of it. So each sends the
account's confirmed address a notice, as a password change already does.
"""

from pathlib import Path

import httpx2
import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from altero.models import User
from altero.services import emailverify
from altero.services.mail import Message
from altero.settings import Settings
from tests.test_oauth import authorize, code_from, make_client, pkce
from tests.test_web_link import start_session
from tests.test_web_passkeys import enrol
from tests.test_web_routes import PASSWORD, csrf_headers, register


class Outbox:
    """A mailer that keeps what it was given."""

    def __init__(self) -> None:
        self.sent: list[Message] = []

    async def send(self, message: Message) -> bool:
        self.sent.append(message)
        return True


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """The test client's own address, which a passkey is bound to."""
    return Settings(
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.sqlite'}",
        storage_path=tmp_path / "storage",
        public_url="http://testserver",
    )


@pytest.fixture
async def outbox(app: FastAPI, client: httpx2.AsyncClient, session: AsyncSession) -> Outbox:
    """A signed-in account with a confirmed address, and its mail."""
    assert (await register(client)).status_code == 201
    user = await session.scalar(select(User).where(User.username == "ada"))
    assert user is not None
    await emailverify.confirm(session, await emailverify.issue(session, user, "ada@example.org"))
    box = Outbox()
    app.state.mailer = box
    return box


def told(outbox: Outbox) -> list[str]:
    assert all(message.to == "ada@example.org" for message in outbox.sent)
    return [message.subject for message in outbox.sent]


async def test_adding_a_passkey(client: httpx2.AsyncClient, outbox: Outbox) -> None:
    await enrol(client, name="Laptop")

    assert told(outbox) == ["A passkey was added to your altero account"]
    assert "Laptop" in outbox.sent[0].body


async def test_creating_an_api_key(client: httpx2.AsyncClient, outbox: Outbox) -> None:
    response = await client.post(
        "/web/account/keys",
        json={"name": "Scripts", "currentPassword": PASSWORD},
        headers=csrf_headers(client),
    )
    assert response.status_code == 201, response.text

    assert told(outbox) == ["An API key was created for your altero account"]
    assert "Scripts" in outbox.sent[0].body


async def test_linking_a_desktop_client(client: httpx2.AsyncClient, outbox: Outbox) -> None:
    token = await start_session(client)
    response = await client.post(
        "/web/link/approve",
        json={"token": token, "currentPassword": PASSWORD},
        headers=csrf_headers(client),
    )
    assert response.status_code == 204, response.text

    assert told(outbox) == ["A Zotero client was connected to your altero account"]
    # Where the request came from, which is what tells it apart.
    assert "127.0.0.1" in outbox.sent[0].body


async def approve(client: httpx2.AsyncClient, scope: str) -> None:
    _verifier, challenge = pkce()
    started = await authorize(client, challenge=challenge, scope=scope)
    handle = started.headers["location"].split("request=")[1]
    decided = await client.post(
        f"/web/oauth/pending/{handle}",
        json={"approve": True, "currentPassword": PASSWORD},
        headers=csrf_headers(client),
    )
    assert decided.status_code == 200, decided.text
    assert code_from(decided.json()["redirect"])


async def test_approving_an_application(
    client: httpx2.AsyncClient, session: AsyncSession, outbox: Outbox
) -> None:
    await make_client(session)

    await approve(client, "openid library.read")

    assert told(outbox) == ["An application was connected to your altero account"]
    assert "Notebook" in outbox.sent[0].body


async def test_approving_it_again_for_nothing_new_is_quiet(
    client: httpx2.AsyncClient, session: AsyncSession, outbox: Outbox
) -> None:
    """Signing in to an application every day should not mail every day."""
    await make_client(session)
    await approve(client, "openid library.read")
    await approve(client, "openid library.read")
    await approve(client, "openid")

    assert len(outbox.sent) == 1


async def test_approving_it_for_more_is_told_again(
    client: httpx2.AsyncClient, session: AsyncSession, outbox: Outbox
) -> None:
    await make_client(session)
    await approve(client, "openid")
    await approve(client, "openid library.read")

    assert len(outbox.sent) == 2


# --------------------------------------------------------------------------
# A new password, and what it leaves working
# --------------------------------------------------------------------------


async def lasting_ways_in(session: AsyncSession) -> dict[str, int]:
    """Count what keeps an account open without its password."""
    from sqlalchemy import func

    from altero.models import ApiKey, FederatedIdentity, PasskeyCredential
    from altero.models.oauth import OAuthGrant

    counts = {}
    for name, model in (
        ("keys", ApiKey),
        ("passkeys", PasskeyCredential),
        ("identities", FederatedIdentity),
        ("applications", OAuthGrant),
    ):
        counts[name] = await session.scalar(select(func.count()).select_from(model)) or 0
    return counts


@pytest.fixture
async def furnished(
    client: httpx2.AsyncClient, session: AsyncSession, outbox: Outbox
) -> AsyncSession:
    """The account holds one of every lasting way in."""
    from altero.models import FederatedIdentity, IdentityProvider

    await enrol(client)
    created = await client.post(
        "/web/account/keys",
        json={"name": "Scripts", "currentPassword": PASSWORD},
        headers=csrf_headers(client),
    )
    assert created.status_code == 201
    await make_client(session)
    await approve(client, "openid library.read")
    provider = IdentityProvider(slug="campus", kind="oidc", display_name="Campus")
    session.add(provider)
    await session.flush()
    user = await session.scalar(select(User).where(User.username == "ada"))
    assert user is not None
    session.add(
        FederatedIdentity(user_id=user.id, provider_id=provider.id, subject="ada-at-campus")
    )
    await session.commit()
    outbox.sent.clear()
    assert await lasting_ways_in(session) == {
        "keys": 1,
        "passkeys": 1,
        "identities": 1,
        "applications": 1,
    }
    return session


class TestANewPassword:
    async def test_it_says_what_keeps_working(
        self, client: httpx2.AsyncClient, furnished: AsyncSession, outbox: Outbox
    ) -> None:
        """Changing a password is often routine, and would otherwise silently
        stop every synced client. So it leaves them, and says so -- the notice
        used to read as though the change had locked everybody else out."""
        changed = await client.post(
            "/web/account/password",
            json={"currentPassword": PASSWORD, "newPassword": "another long passphrase"},
            headers=csrf_headers(client),
        )
        assert changed.status_code == 204, changed.text

        assert await lasting_ways_in(furnished) == {
            "keys": 1,
            "passkeys": 1,
            "identities": 1,
            "applications": 1,
        }
        assert told(outbox) == ["Your altero password was changed"]
        assert "keep working" in outbox.sent[0].body

    async def test_it_can_take_every_other_way_in_with_it(
        self, client: httpx2.AsyncClient, furnished: AsyncSession, outbox: Outbox
    ) -> None:
        """What somebody who suspects the account was taken over wants."""
        changed = await client.post(
            "/web/account/password",
            json={
                "currentPassword": PASSWORD,
                "newPassword": "another long passphrase",
                "revokeCredentials": True,
            },
            headers=csrf_headers(client),
        )
        assert changed.status_code == 204, changed.text

        assert await lasting_ways_in(furnished) == {
            "keys": 0,
            "passkeys": 0,
            "identities": 0,
            "applications": 0,
        }
        assert "were removed" in outbox.sent[0].body

    async def test_a_reset_tells_the_owner_and_can_take_them_too(
        self, client: httpx2.AsyncClient, furnished: AsyncSession, outbox: Outbox
    ) -> None:
        from altero.services import passwordreset

        user = await furnished.scalar(select(User).where(User.username == "ada"))
        assert user is not None
        token = await passwordreset.issue(furnished, user)

        reset = await client.post(
            "/web/auth/reset",
            json={"token": token, "password": "another long passphrase", "revokeCredentials": True},
        )
        assert reset.status_code == 200, reset.text

        furnished.expunge_all()
        assert await lasting_ways_in(furnished) == {
            "keys": 0,
            "passkeys": 0,
            "identities": 0,
            "applications": 0,
        }
        assert told(outbox) == ["Your altero password was changed"]
