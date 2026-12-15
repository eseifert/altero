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
        f"/web/link/{token}/approve",
        json={"currentPassword": PASSWORD},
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
