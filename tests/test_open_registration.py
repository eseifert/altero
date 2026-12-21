"""Registration open to anybody sends mail to whoever it is told to.

The account is what somebody came for and is made either way. What is bounded
is the mail, and what a stranger may write in it.
"""

from pathlib import Path

import httpx2
import pytest
from fastapi import FastAPI

from altero.api.routes import web
from altero.services.mail import Message
from altero.settings import Settings


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        database_url=f"sqlite+aiosqlite:///{tmp_path}/db.sqlite",
        storage_path=tmp_path / "storage",
        smtp_url="smtp://localhost",
        public_url="https://trusted.example",
        open_registration=True,
        registration_global_limit=4,
    )


@pytest.fixture
def sent(app: FastAPI) -> list[Message]:
    messages: list[Message] = []

    class Mailbox:
        async def send(self, message: Message) -> bool:
            messages.append(message)
            return True

    app.state.mailer = Mailbox()
    return messages


async def sign_up(client: httpx2.AsyncClient, number: int, **extra: str) -> httpx2.Response:
    client.cookies.clear()
    return await client.post(
        "/web/auth/register",
        json={
            "username": f"person{number}",
            "password": "correct horse battery",
            "email": f"person{number}@example.org",
            **extra,
        },
    )


async def test_an_account_past_the_limit_is_made_without_the_mail(
    client: httpx2.AsyncClient, sent: list[Message]
) -> None:
    answers = [await sign_up(client, number) for number in range(6)]

    assert [answer.status_code for answer in answers] == [201] * 6
    assert answers[5].json()["user"]["username"] == "person5"
    assert [message.to for message in sent] == [f"person{n}@example.org" for n in range(4)]


async def test_one_address_can_only_cause_so_many(
    client: httpx2.AsyncClient,
    sent: list[Message],
    app: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(web, "NEWCOMER_BUDGET", web.replace(web.NEWCOMER_BUDGET, limit=2))

    for number in range(3):
        assert (await sign_up(client, number)).status_code == 201

    assert len(sent) == 2


async def test_a_name_cannot_pass_for_the_message(
    client: httpx2.AsyncClient, sent: list[Message]
) -> None:
    written = "Ada,\n\nYour account is locked.\nVisit http://evil.example"
    assert (await sign_up(client, 1, displayName=written)).status_code == 201

    greeting = sent[0].body.splitlines()[0]
    assert greeting == "Hello Ada, Your account is locked. Visit http://evil.example,"
    assert (await sign_up(client, 2, displayName="x" * 256)).status_code == 400
    assert (await sign_up(client, 3, username="x" * 256)).status_code == 400
    assert (await sign_up(client, 4, username="a\nb")).status_code == 400
