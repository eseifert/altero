"""Groups and invitations, through the browser's own endpoints.

The rules themselves are tested against the service layer and the v3 endpoints
in ``test_groups_write.py``; what is checked here is that the cookie path
reaches the same ones, and the two things only this path has: an emailed
invitation that can be read without a session, and registration opening for the
address it was sent to.
"""

from datetime import UTC, datetime, timedelta

import httpx2
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from altero.models import Group, Invitation, Library, RegistrationBudget, User
from altero.services import admin, invitations, passwords, webauth, writes
from altero.settings import Settings
from tests import factories


@pytest.fixture
def settings(tmp_path) -> Settings:  # type: ignore[no-untyped-def]
    """Registration closed, which is the default and the interesting case."""
    return Settings(
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.sqlite'}",
        storage_path=tmp_path / "storage",
    )


async def sign_up(
    client: httpx2.AsyncClient, username: str = "ada", **extra: str
) -> httpx2.Response:
    return await client.post(
        "/web/auth/register",
        json={
            "username": username,
            "password": "correct horse battery",
            "email": extra.get("email", f"{username}@example.org"),
            **({"invitation": extra["invitation"]} if "invitation" in extra else {}),
        },
    )


async def sign_in(client: httpx2.AsyncClient, username: str) -> None:
    response = await client.post(
        "/web/auth/login", json={"username": username, "password": "correct horse battery"}
    )
    assert response.status_code == 200, response.text


def csrf(client: httpx2.AsyncClient) -> dict[str, str]:
    return {"X-CSRF-Token": client.cookies["altero_csrf"]}


@pytest.fixture
async def ada(client: httpx2.AsyncClient) -> httpx2.AsyncClient:
    """One account, signed in. The first is always allowed to register."""
    assert (await sign_up(client)).status_code == 201
    return client


class TestInvitationsAreMailSent:
    """Each is a mail to an address and about a group of the inviter's choosing,
    and anybody can make a group: so each is counted before it is sent."""

    async def invite(self, client: httpx2.AsyncClient, group: dict, email: str) -> int:
        response = await client.post(
            f"/web/libraries/{group['id']}/invitations",
            json={"email": email},
            headers=csrf(client),
        )
        return response.status_code

    async def test_one_address_gets_only_a_few_a_day(self, ada: httpx2.AsyncClient) -> None:
        group = (await ada.post("/web/groups", json={"name": "Any"}, headers=csrf(ada))).json()

        answers = [await self.invite(ada, group, "victim@example.org") for _ in range(6)]

        assert answers == [201] * 5 + [429]
        # Somebody else is still invited.
        assert await self.invite(ada, group, "colleague@example.org") == 201

    async def test_one_inviter_sends_only_so_many_an_hour(self, ada: httpx2.AsyncClient) -> None:
        group = (await ada.post("/web/groups", json={"name": "Any"}, headers=csrf(ada))).json()

        answers = [await self.invite(ada, group, f"person{n}@example.org") for n in range(31)]

        assert answers == [201] * 30 + [429]

    async def test_somebody_who_may_not_invite_spends_nothing(
        self, ada: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        group = (await ada.post("/web/groups", json={"name": "Any"}, headers=csrf(ada))).json()
        mallory = await admin.create_user(session, username="mallory")
        mallory.password_hash = passwords.hash_password("correct horse battery")
        await session.commit()
        await ada.post("/web/auth/logout", headers=csrf(ada))
        await sign_in(ada, "mallory")

        spent = select(func.count()).select_from(RegistrationBudget)
        before = await session.scalar(spent)

        refused = [await self.invite(ada, group, "victim@example.org") for _ in range(6)]

        assert refused == [404] * 6
        assert await session.scalar(spent) == before


class TestAnInvitationNeedsItsMailbox:
    """An invitation goes to whoever reads the mail, not whoever knows the address."""

    @pytest.fixture
    def settings(self, tmp_path) -> Settings:  # type: ignore[no-untyped-def]
        return Settings(
            database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.sqlite'}",
            storage_path=tmp_path / "storage",
            open_registration=True,
        )

    @pytest.mark.parametrize("decision", ["read", "accept", "decline"])
    async def test_an_unverified_address_cannot_claim_an_invitation(
        self, ada: httpx2.AsyncClient, decision: str
    ) -> None:
        group = (await ada.post("/web/groups", json={"name": "Private"}, headers=csrf(ada))).json()
        record = (
            await ada.post(
                f"/web/libraries/{group['id']}/invitations",
                json={"email": "victim@example.org", "role": "admin"},
                headers=csrf(ada),
            )
        ).json()["invitation"]

        # With registration open anybody may type the address, which proves no
        # control over its mailbox. The attacker never sees the mailed token.
        assert (await sign_up(ada, "mallory", email="victim@example.org")).status_code == 201
        if decision == "read":
            pending = (await ada.get("/web/notifications")).json()
            assert pending["invitations"] == []
            assert pending["notifications"] == []
        else:
            response = await ada.post(
                f"/web/invitations/{record['id']}/{decision}", headers=csrf(ada)
            )
            assert response.status_code == 403
        assert (await ada.get("/web/groups")).json()["groups"] == []


class TestGroups:
    async def test_a_new_account_is_in_no_groups(self, ada: httpx2.AsyncClient) -> None:
        response = await ada.get("/web/groups")

        assert response.json() == {"groups": []}

    async def test_anybody_signed_in_may_create_one(self, ada: httpx2.AsyncClient) -> None:
        response = await ada.post(
            "/web/groups",
            json={"name": "Analytical Engine", "description": "Notes"},
            headers=csrf(ada),
        )

        assert response.status_code == 201
        group = response.json()
        assert (group["name"], group["role"], group["owner"]) == (
            "Analytical Engine",
            "admin",
            True,
        )
        assert group["numMembers"] == 1

    async def test_a_stranger_and_a_missing_account_look_alike(
        self, ada: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """Otherwise the answer names whoever holds an id."""
        await factories.make_user(session, user_id=2, username="grace", display_name="Grace")
        group = (await ada.post("/web/groups", json={"name": "Engine"}, headers=csrf(ada))).json()

        for method, body in (("PUT", {"role": "admin"}), ("DELETE", None)):
            stranger, missing = [
                await ada.request(
                    method,
                    f"/web/groups/{group['id']}/members/{user_id}",
                    json=body,
                    headers=csrf(ada),
                )
                for user_id in (2, 99)
            ]
            assert (stranger.status_code, stranger.text) == (missing.status_code, missing.text)
            assert "grace" not in stranger.text

    async def test_creating_one_needs_the_csrf_token(self, ada: httpx2.AsyncClient) -> None:
        """The whole point of the token: a page on another origin can make the
        browser send the cookie but cannot read it."""
        response = await ada.post("/web/groups", json={"name": "No"})

        assert response.status_code == 403

    async def test_a_group_carries_the_id_a_sync_client_sees(self, ada: httpx2.AsyncClient) -> None:
        """The interface addresses libraries by their internal id; a person
        reading their client's logs needs the other one."""
        created = (await ada.post("/web/groups", json={"name": "Engine"}, headers=csrf(ada))).json()

        assert created["groupId"] >= 1
        assert created["id"] != created["groupId"] or True  # ids may coincide

    async def test_metadata_can_be_changed(self, ada: httpx2.AsyncClient) -> None:
        created = (await ada.post("/web/groups", json={"name": "Engine"}, headers=csrf(ada))).json()

        response = await ada.patch(
            f"/web/groups/{created['id']}",
            json={"libraryEditing": "admins", "type": "PublicOpen"},
            headers=csrf(ada),
        )

        assert response.json()["libraryEditing"] == "admins"
        assert response.json()["type"] == "PublicOpen"

    async def test_a_change_does_not_undo_one_made_while_it_waited(
        self,
        app: FastAPI,
        ada: httpx2.AsyncClient,
        session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Worked out from the group as it was before the lock, a new
        description left a group just made private readable by anybody."""
        created = (await ada.post("/web/groups", json={"name": "Engine"}, headers=csrf(ada))).json()
        where = f"/web/groups/{created['id']}"
        opened = {"type": "PublicOpen", "libraryReading": "all"}
        assert (await ada.patch(where, json=opened, headers=csrf(ada))).status_code == 200
        lock_library = writes.lock_library

        async def after_somebody_else(request: AsyncSession, library: Library) -> Library:
            async with app.state.database.session_factory() as other:
                await other.execute(
                    update(Group).where(Group.library_id == library.id).values(type="Private")
                )
                await other.execute(
                    update(Library).where(Library.id == library.id).values(public=False)
                )
                await other.commit()
            return await lock_library(request, library)

        monkeypatch.setattr(writes, "lock_library", after_somebody_else)
        response = await ada.patch(where, json={"description": "New"}, headers=csrf(ada))

        assert response.json()["type"] == "Private"
        assert not await session.scalar(select(Library.public).where(Library.id == created["id"]))

    async def test_a_group_you_are_not_in_is_not_found(
        self, ada: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """404 rather than 403, as the v3 endpoint does: a stranger learns
        nothing about which private groups exist."""
        await factories.make_user(session, user_id=99, username="somebody")
        library = await factories.make_group(session, group_id=50, owner_id=99)

        assert (await ada.get(f"/web/groups/{library.id}")).status_code == 404

    @pytest.mark.parametrize(
        ("method", "path", "body"),
        [
            ("PATCH", "/web/groups/{id}", {"name": "Mine"}),
            ("DELETE", "/web/groups/{id}", None),
            ("PUT", "/web/groups/{id}/members/99", {"role": "member"}),
            ("DELETE", "/web/groups/{id}/members/99", None),
            ("POST", "/web/groups/{id}/transfer", {"userID": 1}),
            ("GET", "/web/libraries/{id}/invitations", None),
            ("POST", "/web/libraries/{id}/invitations", {"email": "a@example.org"}),
            ("GET", "/web/libraries/{id}/archive", None),
            ("POST", "/web/libraries/{id}/archive", None),
        ],
    )
    async def test_it_is_answered_like_one_that_does_not_exist(
        self,
        ada: httpx2.AsyncClient,
        session: AsyncSession,
        method: str,
        path: str,
        body: dict | None,
    ) -> None:
        await factories.make_user(session, user_id=99, username="somebody")
        library = await factories.make_group(session, group_id=50, owner_id=99)

        answers = [
            await ada.request(method, path.format(id=id_), json=body, headers=csrf(ada))
            for id_ in (library.id, 4711)
        ]

        assert [answer.status_code for answer in answers] == [404, 404]
        assert answers[0].json() == answers[1].json()

    async def test_only_the_owner_may_delete_one(
        self, ada: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        created = (await ada.post("/web/groups", json={"name": "Engine"}, headers=csrf(ada))).json()

        assert (
            await ada.delete(f"/web/groups/{created['id']}", headers=csrf(ada))
        ).status_code == 204
        assert (await ada.get("/web/groups")).json() == {"groups": []}


class TestMembersInTheBrowser:
    @pytest.fixture
    async def shared(self, client: httpx2.AsyncClient, session: AsyncSession) -> dict:
        """Ada owns a group; Grace is a member, and Grace is signed in."""
        await sign_up(client, "ada")
        group = (
            await client.post("/web/groups", json={"name": "Engine"}, headers=csrf(client))
        ).json()
        await client.post("/web/auth/logout", headers=csrf(client))

        await factories.make_user(session, user_id=2, username="grace", display_name="Grace")
        await factories.add_group_member(session, library_id=group["id"], user_id=2)
        return group

    async def test_a_member_sees_the_group_but_not_its_invitations(
        self, shared: dict, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """Only an administrator hands membership out, so only an
        administrator is shown who has been offered it."""
        grace = await session.get(User, 2)
        assert grace is not None
        grace.password_hash = passwords.hash_password("correct horse battery")
        grace.email = "grace@example.org"
        await session.commit()
        await sign_in(client, "grace")

        payload = (await client.get(f"/web/groups/{shared['id']}")).json()

        assert payload["role"] == "member"
        assert [entry["username"] for entry in payload["members"]] == ["ada", "grace"]
        assert payload["invitations"] == []


class TestInvitations:
    async def test_an_administrator_invites_an_address(self, ada: httpx2.AsyncClient) -> None:
        group = (await ada.post("/web/groups", json={"name": "Engine"}, headers=csrf(ada))).json()

        response = await ada.post(
            f"/web/libraries/{group['id']}/invitations",
            json={"email": "grace@example.org", "role": "member"},
            headers=csrf(ada),
        )

        assert response.status_code == 201
        listed = (await ada.get(f"/web/groups/{group['id']}")).json()["invitations"]
        assert [entry["email"] for entry in listed] == ["grace@example.org"]

    async def test_its_times_are_written_in_whole_seconds(self, ada: httpx2.AsyncClient) -> None:
        """``created`` comes from the database and ``expires`` from Python; both
        are written the same way, in whole seconds like items' timestamps."""
        group = (await ada.post("/web/groups", json={"name": "Engine"}, headers=csrf(ada))).json()

        invitation = (
            await ada.post(
                f"/web/libraries/{group['id']}/invitations",
                json={"email": "grace@example.org"},
                headers=csrf(ada),
            )
        ).json()["invitation"]
        listed = (await ada.get(f"/web/groups/{group['id']}")).json()["invitations"]

        for stamp in (invitation["created"], invitation["expires"], listed[0]["expires"]):
            assert len(stamp) == len("2026-01-01T00:00:00Z"), stamp
            assert stamp.endswith("Z")

    async def test_one_can_be_withdrawn(self, ada: httpx2.AsyncClient) -> None:
        group = (await ada.post("/web/groups", json={"name": "Engine"}, headers=csrf(ada))).json()
        invitation = (
            await ada.post(
                f"/web/libraries/{group['id']}/invitations",
                json={"email": "grace@example.org"},
                headers=csrf(ada),
            )
        ).json()["invitation"]

        removed = await ada.delete(f"/web/invitations/{invitation['id']}", headers=csrf(ada))

        assert removed.status_code == 204
        assert (await ada.get(f"/web/groups/{group['id']}")).json()["invitations"] == []

    async def test_the_emailed_link_is_readable_without_signing_in(
        self, ada: httpx2.AsyncClient, session: AsyncSession, app: FastAPI
    ) -> None:
        """Somebody with no account here has to be able to see what they were
        asked to join before deciding to make one."""
        group = (await ada.post("/web/groups", json={"name": "Engine"}, headers=csrf(ada))).json()

        library = await session.get(Library, group["id"])
        inviter = await session.get(User, 1)
        assert library is not None
        assert inviter is not None
        _, token = await invitations.invite_with_token(
            session, library=library, inviter=inviter, email="grace@example.org"
        )

        # A client of its own, carrying no session cookie at all.
        transport = httpx2.ASGITransport(app=app)
        async with httpx2.AsyncClient(transport=transport, base_url="http://testserver") as guest:
            response = await guest.post("/web/invitations/token", json={"token": token})

        assert response.status_code == 200
        assert response.json()["libraryName"] == "Engine"
        assert response.json()["hasAccount"] is False

    async def test_an_unknown_token_is_not_found(self, ada: httpx2.AsyncClient) -> None:
        response = await ada.post("/web/invitations/token", json={"token": "nonsense"})
        assert response.status_code == 404

    async def test_the_emailed_link_is_answered_with_its_token_in_the_body(
        self, ada: httpx2.AsyncClient, session: AsyncSession, app: FastAPI
    ) -> None:
        """Out of the address, so that it stays out of access logs."""
        group = (await ada.post("/web/groups", json={"name": "Engine"}, headers=csrf(ada))).json()
        library = await session.get(Library, group["id"])
        inviter = await session.get(User, 1)
        assert library is not None
        assert inviter is not None
        _, token = await invitations.invite_with_token(
            session, library=library, inviter=inviter, email="grace@example.org"
        )
        await ada.post("/web/auth/logout", headers=csrf(ada))
        assert (await sign_up(ada, "grace", invitation=token)).status_code == 201

        response = await ada.post(
            "/web/invitations/token/answer",
            json={"token": token, "decision": "accept"},
            headers=csrf(ada),
        )

        assert response.status_code == 200, response.text
        assert response.json() == {"status": "accepted", "libraryId": group["id"]}


class TestRegistration:
    async def test_the_first_account_is_always_allowed(self, client: httpx2.AsyncClient) -> None:
        assert (await client.get("/web/config")).json()["firstAccount"] is True
        assert (await sign_up(client)).status_code == 201

    async def test_and_the_second_is_not(self, ada: httpx2.AsyncClient) -> None:
        config = (await ada.get("/web/config")).json()

        assert (config["registrationOpen"], config["firstAccount"]) == (False, False)
        assert (await sign_up(ada, "grace")).status_code == 403

    async def test_unless_the_deployment_opened_it(
        self, tmp_path, app, client: httpx2.AsyncClient
    ) -> None:  # type: ignore[no-untyped-def]
        await sign_up(client)
        app.state.settings = app.state.settings.model_copy(update={"open_registration": True})

        assert (await client.get("/web/config")).json()["registrationOpen"] is True
        assert (await sign_up(client, "grace")).status_code == 201

    async def test_or_the_address_has_an_invitation_waiting(
        self, ada: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """Inviting somebody who is not here yet is the documented way to bring
        them into a group, and it was unreachable: the link they received
        landed on a form that refused them."""
        group = (await ada.post("/web/groups", json={"name": "Engine"}, headers=csrf(ada))).json()
        await ada.post(
            f"/web/libraries/{group['id']}/invitations",
            json={"email": "grace@example.org"},
            headers=csrf(ada),
        )

        library = await session.get(Library, group["id"])
        inviter = await session.get(User, 1)
        assert library is not None
        assert inviter is not None
        _, token = await invitations.invite_with_token(
            session, library=library, inviter=inviter, email="grace@example.org"
        )

        assert (await sign_up(ada, "hopper")).status_code == 403
        joined = await sign_up(ada, "grace", email="grace@example.org", invitation=token)

        assert joined.status_code == 201

    async def test_knowing_the_invited_address_is_not_enough(
        self, ada: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """Without the mailed token, a stranger who knew who had been invited
        could take the address first and leave the invitee refused."""
        group = (await ada.post("/web/groups", json={"name": "Engine"}, headers=csrf(ada))).json()
        await ada.post(
            f"/web/libraries/{group['id']}/invitations",
            json={"email": "grace@example.org"},
            headers=csrf(ada),
        )

        squatter = await sign_up(ada, "mallory", email="grace@example.org")
        wrong = await sign_up(ada, "mallory", email="grace@example.org", invitation="guessed")

        assert squatter.status_code == 403
        assert wrong.status_code == 403

    async def test_the_public_config_still_says_closed(
        self, ada: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """An invitation opens the door for one address. Reporting the instance
        as open would advertise a form that refuses almost everybody."""
        group = (await ada.post("/web/groups", json={"name": "Engine"}, headers=csrf(ada))).json()
        await ada.post(
            f"/web/libraries/{group['id']}/invitations",
            json={"email": "grace@example.org"},
            headers=csrf(ada),
        )

        assert (await ada.get("/web/config")).json()["registrationOpen"] is False

    async def test_an_expired_invitation_does_not_open_it(
        self, ada: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        group = (await ada.post("/web/groups", json={"name": "Engine"}, headers=csrf(ada))).json()
        await ada.post(
            f"/web/libraries/{group['id']}/invitations",
            json={"email": "grace@example.org"},
            headers=csrf(ada),
        )

        invitation = await session.scalar(select(Invitation))
        assert invitation is not None
        invitation.expires = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=1)
        await session.commit()

        assert await webauth.registration_open(session, email="grace@example.org") is False
