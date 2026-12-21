"""Administering a group through the v3 API.

Upstream keeps all of this behind a superuser credential no API key can
present, so there is no reference implementation to compare against -- only the
shape of a group, which ``GET /groups/<id>`` publishes. What is asserted here
is therefore altero's own rule set, and the point of writing it down is that
the rules are the whole of the protection: a group is a library, and who may
restructure one is the same question as who may read it.
"""

from dataclasses import replace
from datetime import UTC, datetime

import httpx2
import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from altero.api.deps import MAX_ID
from altero.errors import ForbiddenError, NotFoundError
from altero.models import (
    Collection,
    Group,
    GroupMember,
    Invitation,
    Item,
    Library,
    LibraryType,
    RegistrationBudget,
    Tag,
    User,
)
from altero.services import admin, invitations
from altero.services.mail import Message
from tests import factories

ALICE = "AliceKeyAliceKeyAliceKey"
BOB = "BobKeyBobKeyBobKeyBobKey"
CAROL = "CarolKeyCarolKeyCarolKey"

AS_ALICE = {"Zotero-API-Key": ALICE}
AS_BOB = {"Zotero-API-Key": BOB}
AS_CAROL = {"Zotero-API-Key": CAROL}

JSON = {"Content-Type": "application/json"}


@pytest.fixture
async def people(session: AsyncSession) -> None:
    """Three accounts, each with a key that reaches groups."""
    for user_id, name, key in ((1, "alice", ALICE), (2, "bob", BOB), (3, "carol", CAROL)):
        await factories.make_user(session, user_id=user_id, username=name, display_name=name)
        await factories.make_api_key(
            session, key=key, user_id=user_id, all_groups_read=True, all_groups_write=True
        )


async def make(client: httpx2.AsyncClient, **payload: object) -> dict:
    payload.setdefault("name", "Kollaps")
    response = await client.post("/groups", json=payload, headers=AS_ALICE)
    assert response.status_code == 201, response.text
    return response.json()


async def join(session: AsyncSession, group: dict, username: str, role: str = "member") -> None:
    """Make somebody a member the way an operator does, without an invitation."""
    library = await session.scalar(
        select(Library).where(Library.type == LibraryType.GROUP, Library.owner_id == group["id"])
    )
    assert library is not None
    await admin.add_group_member(session, library, username=username, role=role)


async def confirm_address(session: AsyncSession, user_id: int, email: str) -> None:
    user = await session.get(User, user_id)
    assert user is not None
    user.email = email
    user.email_verified = datetime.now(UTC).replace(tzinfo=None)
    await session.commit()


class Mailbox:
    def __init__(self) -> None:
        self.messages: list[Message] = []

    async def send(self, message: Message) -> bool:
        self.messages.append(message)
        return True


class TestInviting:
    """Nobody joins a group without accepting.

    Adding an account outright let the administrator of any group -- and anybody
    can make one -- put any account into it, where a key granting "all groups"
    would sync it, and hand the group to them. Members are invited -- by
    address, as in the browser, or by naming their account -- and join when they
    accept.
    """

    @pytest.fixture(autouse=True)
    def mailbox(self, app: FastAPI) -> Mailbox:
        app.state.mailer = Mailbox()
        return app.state.mailer

    async def test_an_address_is_invited(
        self, people, client: httpx2.AsyncClient, session: AsyncSession, mailbox: Mailbox
    ) -> None:
        await confirm_address(session, 2, "bob@example.org")
        group = await make(client)

        response = await client.post(
            f"/groups/{group['id']}/users",
            json={"email": "bob@example.org", "permission": "read"},
            headers=AS_ALICE,
        )

        assert response.status_code == 202
        assert response.json()["invitation"]["permission"] == "read"
        assert [message.to for message in mailbox.messages] == ["bob@example.org"]
        assert (await client.get(f"/groups/{group['id']}", headers=AS_BOB)).status_code == 404

        invitation = await session.scalar(select(Invitation))
        assert invitation is not None
        bob = await session.get(User, 2)
        assert bob is not None
        await invitations.accept(session, invitation, bob)
        assert (await client.get(f"/groups/{group['id']}", headers=AS_BOB)).status_code == 200

    async def test_the_answer_does_not_say_whether_an_address_has_an_account(
        self, people, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        await confirm_address(session, 2, "bob@example.org")
        group = await make(client)

        def shape(response: httpx2.Response) -> tuple:
            body = response.json()["invitation"]
            return response.status_code, sorted(body), body["role"], body["status"]

        known, unknown = [
            await client.post(
                f"/groups/{group['id']}/users", json={"email": address}, headers=AS_ALICE
            )
            for address in ("bob@example.org", "nobody@example.org")
        ]

        assert shape(known) == shape(unknown)

    async def test_a_member_is_not_invited_again(
        self, people, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """The administrator can see the roster, so saying so tells them nothing."""
        await confirm_address(session, 2, "bob@example.org")
        group = await make(client)
        await join(session, group, "bob")

        again = await client.post(
            f"/groups/{group['id']}/users", json={"email": "bob@example.org"}, headers=AS_ALICE
        )

        assert again.status_code == 400

    @pytest.mark.parametrize("named", [{"username": "bob"}, {"userID": 2}])
    async def test_an_account_is_invited_rather_than_added(
        self, people, client: httpx2.AsyncClient, session: AsyncSession, named: dict
    ) -> None:
        """Without an address to send to, the account itself is the addressee."""
        group = await make(client)

        response = await client.post(f"/groups/{group['id']}/users", json=named, headers=AS_ALICE)

        assert response.status_code == 202
        assert (await client.get(f"/groups/{group['id']}", headers=AS_BOB)).status_code == 404
        bob = await session.get(User, 2)
        assert bob is not None
        [invitation] = await invitations.pending_for_user(session, bob)
        await invitations.accept(session, invitation, bob)
        assert (await client.get(f"/groups/{group['id']}", headers=AS_BOB)).status_code == 200

    async def test_a_username_is_found_without_regard_to_case(
        self, people, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        group = await make(client)

        response = await client.post(
            f"/groups/{group['id']}/users", json={"username": "BOB"}, headers=AS_ALICE
        )

        assert response.status_code == 202
        bob = await session.get(User, 2)
        assert bob is not None
        assert len(await invitations.pending_for_user(session, bob)) == 1

    async def test_only_the_account_invited_may_answer(
        self, people, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        group = await make(client)
        await client.post(f"/groups/{group['id']}/users", json={"userID": 2}, headers=AS_ALICE)
        invitation = await session.scalar(select(Invitation))
        assert invitation is not None
        carol = await session.get(User, 3)
        assert carol is not None

        with pytest.raises(ForbiddenError):
            await invitations.accept(session, invitation, carol)
        assert await invitations.pending_for_user(session, carol) == []

    async def test_the_answer_does_not_say_whether_an_account_exists(
        self, people, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """Nor anything else about it: the invitation is not returned."""
        carol = await session.get(User, 3)
        assert carol is not None
        carol.disabled_at = datetime.now(UTC).replace(tzinfo=None)
        await session.commit()
        group = await make(client)

        answers = [
            await client.post(f"/groups/{group['id']}/users", json=named, headers=AS_ALICE)
            for named in (
                {"username": "bob"},
                {"username": "nobody"},
                {"userID": 3},
                {"userID": 99},
                {"userID": MAX_ID},
            )
        ]

        assert {(answer.status_code, answer.content) for answer in answers} == {(202, b"")}

    async def test_an_invitation_to_an_account_is_not_listed_to_the_group(
        self, people, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """Its presence would say the account exists, and its address whose it is."""
        group = await make(client)
        await client.post(
            f"/groups/{group['id']}/users", json={"username": "bob"}, headers=AS_ALICE
        )
        library = await session.scalar(
            select(Library).where(
                Library.type == LibraryType.GROUP, Library.owner_id == group["id"]
            )
        )
        assert library is not None
        bob = await session.get(User, 2)
        assert bob is not None

        assert len(await invitations.pending_for_user(session, bob)) == 1
        assert await invitations.pending_for_library(session, library) == []

    async def test_an_invitation_to_an_account_cannot_be_found_by_id(
        self, people, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """Revoking it by id would confirm that the account exists."""
        group = await make(client)
        await client.post(
            f"/groups/{group['id']}/users", json={"username": "bob"}, headers=AS_ALICE
        )
        invitation = await session.scalar(select(Invitation))
        assert invitation is not None
        alice = await session.get(User, 1)
        assert alice is not None

        with pytest.raises(NotFoundError):
            await invitations.revoke(session, invitation, alice)

    async def test_inviting_an_account_again_renews_its_invitation(
        self, people, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        group = await make(client)

        for body in ({"username": "bob"}, {"userID": 2, "role": "admin"}):
            await client.post(f"/groups/{group['id']}/users", json=body, headers=AS_ALICE)

        bob = await session.get(User, 2)
        assert bob is not None
        [invitation] = await invitations.pending_for_user(session, bob)
        assert invitation.role == "admin"

    async def test_a_member_is_not_invited_again_by_name(
        self, people, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """As by address: the administrator can see the roster."""
        group = await make(client)
        await join(session, group, "bob")

        again = await client.post(
            f"/groups/{group['id']}/users", json={"username": "bob"}, headers=AS_ALICE
        )

        assert again.status_code == 400
        assert "already a member" in again.text

    async def test_one_addressee_is_named(self, people, client: httpx2.AsyncClient) -> None:
        group = await make(client)

        answers = {
            repr(body): (
                await client.post(f"/groups/{group['id']}/users", json=body, headers=AS_ALICE)
            ).status_code
            for body in (
                {},
                {"email": "bob@example.org", "username": "bob"},
                {"username": "bob", "userID": 2},
                {"userID": True},
                {"userID": 0},
                {"userID": MAX_ID + 1},
                {"userID": "2"},
                {"username": 2},
                {"username": " "},
            )
        }

        assert set(answers.values()) == {400}, answers

    async def test_an_offer_out_of_range_is_refused_whoever_is_named(
        self, people, client: httpx2.AsyncClient
    ) -> None:
        """Checked before the account is looked up, or refusing it would say it exists."""
        group = await make(client)

        answers = [
            await client.post(
                f"/groups/{group['id']}/users",
                json={"username": name, "role": "owner"},
                headers=AS_ALICE,
            )
            for name in ("bob", "nobody")
        ]

        assert [answer.status_code for answer in answers] == [400, 400]
        assert answers[0].text == answers[1].text
        assert "A role must be" in answers[0].text

    async def test_an_account_receives_as_few_invitations_as_an_address(
        self, people, client: httpx2.AsyncClient
    ) -> None:
        """Alike for one that does not exist."""
        group = await make(client)

        async def status(body: dict) -> int:
            response = await client.post(
                f"/groups/{group['id']}/users", json=body, headers=AS_ALICE
            )
            return response.status_code

        bob = [await status(body) for body in [{"username": "bob"}, {"username": "BOB"}] * 3]
        nobody = [await status({"username": "nobody"}) for _ in range(6)]

        assert bob == nobody == [202] * 5 + [429]

    async def test_running_out_does_not_tell_which_id_a_username_has(
        self, people, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """Refusing the id too once the username had run out named the account."""
        group = await make(client)

        async def invite(body: dict) -> tuple[int, str]:
            response = await client.post(
                f"/groups/{group['id']}/users", json=body, headers=AS_ALICE
            )
            return response.status_code, response.text

        for _ in range(5):
            assert await invite({"username": "bob"}) == (202, "")

        assert await invite({"userID": 2}) == await invite({"userID": 77}) == (202, "")
        # Nor is bob invited a sixth time.
        used = await session.scalar(
            select(RegistrationBudget.used).where(
                RegistrationBudget.key == replace(invitations.ACCOUNT_BUDGET, value="2").key
            )
        )
        assert used == 5

    async def test_inviting_an_account_nobody_holds_spends_the_inviters_budget(
        self, people, client: httpx2.AsyncClient
    ) -> None:
        """Otherwise the endpoint is a free oracle for which accounts exist."""
        group = await make(client)

        answers = [
            (
                await client.post(
                    f"/groups/{group['id']}/users",
                    json={"username": f"nobody{number}"},
                    headers=AS_ALICE,
                )
            ).status_code
            for number in range(invitations.INVITER_BUDGET.limit)
        ]
        last = await client.post(
            f"/groups/{group['id']}/users", json={"email": "bob@example.org"}, headers=AS_ALICE
        )

        assert set(answers) == {202}
        assert last.status_code == 429

    async def test_a_confirmed_address_is_mailed_without_being_shown(
        self,
        people,
        app: FastAPI,
        client: httpx2.AsyncClient,
        session: AsyncSession,
        mailbox: Mailbox,
    ) -> None:
        app.state.settings = app.state.settings.model_copy(
            update={"smtp_url": "smtp://relay.example.org", "public_url": "https://z.example.org"}
        )
        await confirm_address(session, 2, "bob@example.org")
        group = await make(client)

        response = await client.post(
            f"/groups/{group['id']}/users", json={"username": "bob"}, headers=AS_ALICE
        )

        assert response.status_code == 202
        assert "bob@example.org" not in response.text
        [message] = mailbox.messages
        assert message.to == "bob@example.org"
        assert "https://z.example.org/app/notifications" in message.body

    @pytest.mark.parametrize("relay", [True, False])
    async def test_nothing_is_mailed_without_a_relay_and_a_confirmed_address(
        self,
        people,
        app: FastAPI,
        client: httpx2.AsyncClient,
        session: AsyncSession,
        mailbox: Mailbox,
        relay: bool,
    ) -> None:
        """Not even to the log, which would name the address to whoever reads it."""
        if relay:
            app.state.settings = app.state.settings.model_copy(
                update={
                    "smtp_url": "smtp://relay.example.org",
                    "public_url": "https://z.example.org",
                }
            )
            bob = await session.get(User, 2)
            assert bob is not None
            bob.email = "bob@example.org"
            await session.commit()
        else:
            await confirm_address(session, 2, "bob@example.org")
        group = await make(client)

        response = await client.post(
            f"/groups/{group['id']}/users", json={"username": "bob"}, headers=AS_ALICE
        )

        assert response.status_code == 202
        assert mailbox.messages == []

    @pytest.mark.parametrize(("method", "body"), [("PUT", {"role": "admin"}), ("DELETE", None)])
    async def test_a_stranger_and_a_missing_account_look_alike(
        self, people, client: httpx2.AsyncClient, method: str, body: dict | None
    ) -> None:
        """Otherwise the answer names whoever holds an id."""
        group = await make(client)

        answers = [
            await client.request(
                method, f"/groups/{group['id']}/users/{user_id}", json=body, headers=AS_ALICE
            )
            for user_id in (2, 99)
        ]

        assert answers[0].status_code == answers[1].status_code == 404
        assert answers[0].text == answers[1].text
        assert "bob" not in answers[0].text


class TestCreating:
    async def test_a_key_creates_a_group_owned_by_its_account(
        self, people, client: httpx2.AsyncClient
    ) -> None:
        group = await make(client, description="A shared library")

        assert group["data"]["name"] == "Kollaps"
        assert group["data"]["owner"] == 1
        assert group["data"]["type"] == "Private"

    async def test_the_creator_becomes_its_administrator(
        self, people, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        group = await make(client)

        response = await client.get(f"/groups/{group['id']}/users", headers=AS_ALICE)

        assert response.json() == [
            {
                "id": 1,
                "username": "alice",
                "displayName": "alice",
                "role": "admin",
                "permission": "inherit",
            }
        ]

    async def test_a_read_only_key_cannot_create_one(
        self, people, session: AsyncSession, client: httpx2.AsyncClient
    ) -> None:
        """Creating a group is the account acting on its own data, and a
        read-only credential is not the account acting."""
        await factories.make_api_key(
            session, key="ReadOnlyReadOnlyReadOnly", user_id=1, library_write=False
        )

        response = await client.post(
            "/groups", json={"name": "No"}, headers={"Zotero-API-Key": "ReadOnlyReadOnlyReadOnly"}
        )

        assert response.status_code == 403

    async def test_an_anonymous_request_cannot_create_one(
        self, people, client: httpx2.AsyncClient
    ) -> None:
        assert (await client.post("/groups", json={"name": "No"})).status_code == 403

    async def test_a_group_needs_a_name(self, people, client: httpx2.AsyncClient) -> None:
        assert (await client.post("/groups", json={}, headers=AS_ALICE)).status_code == 400
        assert (
            await client.post("/groups", json={"name": "  "}, headers=AS_ALICE)
        ).status_code == 400

    async def test_a_property_out_of_range_is_refused(
        self, people, client: httpx2.AsyncClient
    ) -> None:
        response = await client.post(
            "/groups", json={"name": "x", "type": "Whatever"}, headers=AS_ALICE
        )

        assert response.status_code == 400
        assert "must be one of" in response.text

    async def test_a_url_too_long_to_store_is_refused(
        self, people, client: httpx2.AsyncClient
    ) -> None:
        """PostgreSQL failed the request with a 500."""
        url = "https://example.org/" + "ä" * 236
        assert len(url) == 256

        response = await client.post("/groups", json={"name": "x", "url": url}, headers=AS_ALICE)
        group = await make(client, url=url[:255])

        assert response.status_code == 400
        assert response.text == "A group URL may be at most 255 characters"
        assert group["data"]["url"] == url[:255]

    async def test_a_property_that_does_not_exist_is_refused(
        self, people, client: httpx2.AsyncClient
    ) -> None:
        response = await client.post(
            "/groups", json={"name": "x", "colour": "teal"}, headers=AS_ALICE
        )

        assert response.status_code == 400

    async def test_a_key_cannot_create_a_group_in_somebody_elses_name(
        self, people, client: httpx2.AsyncClient
    ) -> None:
        response = await client.post("/groups", json={"name": "x", "owner": 2}, headers=AS_ALICE)

        assert response.status_code == 400

    async def test_what_get_returns_can_be_sent_back(
        self, people, client: httpx2.AsyncClient
    ) -> None:
        """The envelope round-trips, so a client need not unwrap it by hand."""
        group = await make(client, description="original")

        response = await client.put(f"/groups/{group['id']}", json=group, headers=AS_ALICE)

        assert response.status_code == 200
        assert response.json()["data"]["description"] == "original"


class TestMembership:
    async def test_a_stranger_cannot_read_a_private_group(
        self, people, client: httpx2.AsyncClient
    ) -> None:
        """The hole this endpoint set found: a key granting "all groups" used to
        mean every group on the server rather than every group its owner is in,
        so anyone holding one could read every private library on the instance.
        """
        group = await make(client)

        assert (await client.get(f"/groups/{group['id']}", headers=AS_BOB)).status_code == 404
        assert (await client.get(f"/groups/{group['id']}/items", headers=AS_BOB)).status_code == 403

    async def test_a_member_reads_and_writes(
        self, people, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        group = await make(client)
        await join(session, group, "bob")

        assert (await client.get(f"/groups/{group['id']}", headers=AS_BOB)).status_code == 200
        written = await client.post(
            f"/groups/{group['id']}/items",
            json=[{"itemType": "book", "title": "Die Ausgewanderten"}],
            headers=AS_BOB,
        )
        assert written.json()["successful"]

    async def test_only_an_administrator_may_invite_somebody(
        self, people, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        group = await make(client)
        await join(session, group, "bob")

        response = await client.post(
            f"/groups/{group['id']}/users", json={"email": "carol@example.org"}, headers=AS_BOB
        )

        assert response.status_code == 403

    async def test_a_role_can_be_changed(
        self, people, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        group = await make(client)
        await join(session, group, "bob")

        response = await client.put(
            f"/groups/{group['id']}/users/2", json={"role": "admin"}, headers=AS_ALICE
        )

        assert response.json()["role"] == "admin"

    async def test_the_owner_stays_an_administrator(
        self, people, client: httpx2.AsyncClient
    ) -> None:
        """A group whose owner cannot administer it is one only a transfer
        should be able to produce."""
        group = await make(client)

        response = await client.put(
            f"/groups/{group['id']}/users/1", json={"role": "member"}, headers=AS_ALICE
        )

        assert response.status_code == 400

    async def test_the_owner_cannot_be_removed(self, people, client: httpx2.AsyncClient) -> None:
        group = await make(client)

        response = await client.delete(f"/groups/{group['id']}/users/1", headers=AS_ALICE)

        assert response.status_code == 400

    async def test_anybody_may_remove_themselves(
        self, people, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """Leaving is not an administrative act. A member who had to ask is in
        a group they cannot get out of."""
        group = await make(client)
        await join(session, group, "bob")

        left = await client.delete(f"/groups/{group['id']}/users/2", headers=AS_BOB)

        assert left.status_code == 204
        assert (await client.get(f"/groups/{group['id']}", headers=AS_BOB)).status_code == 404

    async def test_a_member_cannot_remove_another(
        self, people, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        group = await make(client)
        for name in ("bob", "carol"):
            await join(session, group, name)

        response = await client.delete(f"/groups/{group['id']}/users/3", headers=AS_BOB)

        assert response.status_code == 403

    async def test_the_member_list_is_for_members(self, people, client: httpx2.AsyncClient) -> None:
        """A public group publishes its contents, not the people who made it."""
        group = await make(client, type="PublicOpen", libraryReading="all")

        assert (await client.get(f"/groups/{group['id']}/items", headers=AS_BOB)).status_code == 200
        assert (await client.get(f"/groups/{group['id']}/users", headers=AS_BOB)).status_code == 404


class TestPolicy:
    async def test_editing_can_be_reserved_for_administrators(
        self, people, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        group = await make(client, libraryEditing="admins")
        await join(session, group, "bob")

        assert (await client.get(f"/groups/{group['id']}/items", headers=AS_BOB)).status_code == 200
        refused = await client.post(
            f"/groups/{group['id']}/items",
            json=[{"itemType": "book", "title": "x"}],
            headers=AS_BOB,
        )
        assert refused.status_code == 403

    async def test_file_uploads_have_a_policy_of_their_own(
        self, people, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """A group can let members add items and still keep the attachments --
        which is where the disk goes -- to its administrators."""
        group = await make(client, fileEditing="admins")
        await join(session, group, "bob")
        created = await client.post(
            f"/groups/{group['id']}/items",
            json=[{"itemType": "attachment", "linkMode": "imported_file", "title": "x"}],
            headers=AS_BOB,
        )
        key = created.json()["successful"]["0"]["key"]

        response = await client.post(
            f"/groups/{group['id']}/items/{key}/file",
            data={
                "md5": "d41d8cd98f00b204e9800998ecf8427e",
                "filename": "x",
                "filesize": "0",
                "mtime": "0",
            },
            headers={**AS_BOB, "If-None-Match": "*"},
        )

        assert response.status_code == 403

    async def test_a_public_group_is_readable_by_anyone(
        self, people, client: httpx2.AsyncClient
    ) -> None:
        group = await make(client, type="PublicOpen", libraryReading="all")

        assert (await client.get(f"/groups/{group['id']}/items")).status_code == 200

    async def test_a_public_group_is_still_not_writable_by_anyone(
        self, people, client: httpx2.AsyncClient
    ) -> None:
        group = await make(client, type="PublicOpen", libraryReading="all")

        response = await client.post(
            f"/groups/{group['id']}/items",
            json=[{"itemType": "book", "title": "x"}],
            headers=AS_CAROL,
        )

        assert response.status_code == 403

    async def test_a_public_group_that_keeps_reading_to_members_is_private(
        self, people, client: httpx2.AsyncClient
    ) -> None:
        """Both halves have to say so. Public as a page is not public as a
        library, and it is the library this server serves."""
        group = await make(client, type="PublicOpen", libraryReading="members")

        assert (await client.get(f"/groups/{group['id']}/items")).status_code == 403


class TestMetadata:
    async def test_it_says_whether_the_requester_administers_it(
        self, people, session: AsyncSession, client: httpx2.AsyncClient
    ) -> None:
        """Upstream's group.test.js: ``meta.isAdmin``, for whoever asks."""
        await factories.make_group(session, group_id=77, owner_id=1, members={2: "member"})

        owner = (await client.get("/groups/77", headers=AS_ALICE)).json()
        member = (await client.get("/groups/77", headers=AS_BOB)).json()
        listed = (await client.get("/users/2/groups", headers=AS_BOB)).json()

        assert owner["meta"] == {"isAdmin": True}
        assert member["meta"] == {"isAdmin": False}
        assert [group["meta"] for group in listed] == [{"isAdmin": False}]

    async def test_put_resets_what_it_leaves_out(self, people, client: httpx2.AsyncClient) -> None:
        group = await make(client, type="PublicOpen", libraryReading="all", description="d")

        response = await client.put(
            f"/groups/{group['id']}", json={"name": "Kollaps"}, headers=AS_ALICE
        )

        assert response.json()["data"]["type"] == "Private"
        assert response.json()["data"]["description"] == ""

    async def test_patch_leaves_the_rest_alone(self, people, client: httpx2.AsyncClient) -> None:
        group = await make(client, type="PublicOpen", libraryReading="all")

        response = await client.patch(
            f"/groups/{group['id']}", json={"description": "changed"}, headers=AS_ALICE
        )

        assert response.json()["data"]["type"] == "PublicOpen"
        assert response.json()["data"]["description"] == "changed"

    async def test_a_rename_moves_the_library_name_too(
        self, people, client: httpx2.AsyncClient
    ) -> None:
        """The library block of every object in the group reports the name, so
        a rename that moved only one of them would show two."""
        group = await make(client)
        await client.post(
            f"/groups/{group['id']}/items",
            json=[{"itemType": "book", "title": "x"}],
            headers=AS_ALICE,
        )

        await client.patch(f"/groups/{group['id']}", json={"name": "Renamed"}, headers=AS_ALICE)
        items = await client.get(f"/groups/{group['id']}/items", headers=AS_ALICE)

        assert items.json()[0]["library"]["name"] == "Renamed"

    async def test_a_write_moves_the_library_version(
        self, people, client: httpx2.AsyncClient
    ) -> None:
        group = await make(client)

        response = await client.patch(
            f"/groups/{group['id']}", json={"description": "d"}, headers=AS_ALICE
        )

        assert response.json()["version"] == group["version"] + 1
        assert response.headers["Last-Modified-Version"] == str(group["version"] + 1)

    async def test_only_an_administrator_may_write(
        self, people, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        group = await make(client)
        await join(session, group, "bob")

        response = await client.patch(
            f"/groups/{group['id']}", json={"name": "Bobs"}, headers=AS_BOB
        )

        assert response.status_code == 403

    async def test_a_read_only_key_is_told_that_first(
        self, people, session: AsyncSession, client: httpx2.AsyncClient
    ) -> None:
        """Being told "not an administrator" would be misleading to somebody
        who is one and is holding the wrong key."""
        group = await make(client)
        await factories.make_api_key(
            session, key="AliceReadsAliceReadsAlic", user_id=1, all_groups_read=True
        )

        response = await client.patch(
            f"/groups/{group['id']}",
            json={"name": "x"},
            headers={"Zotero-API-Key": "AliceReadsAliceReadsAlic"},
        )

        assert response.status_code == 403
        assert "may not write" in response.text


class TestOwnership:
    async def test_the_owner_can_hand_the_group_on(
        self, people, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        group = await make(client)
        await join(session, group, "bob")

        response = await client.patch(f"/groups/{group['id']}", json={"owner": 2}, headers=AS_ALICE)

        assert response.json()["data"]["owner"] == 2
        members = (await client.get(f"/groups/{group['id']}/users", headers=AS_BOB)).json()
        assert {entry["id"]: entry["role"] for entry in members}[2] == "admin"

    async def test_another_administrator_cannot(
        self, people, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        group = await make(client)
        await join(session, group, "bob", role="admin")

        response = await client.patch(f"/groups/{group['id']}", json={"owner": 2}, headers=AS_BOB)

        assert response.status_code == 403

    async def test_it_cannot_be_handed_to_a_stranger(
        self, people, client: httpx2.AsyncClient
    ) -> None:
        group = await make(client)

        response = await client.patch(f"/groups/{group['id']}", json={"owner": 3}, headers=AS_ALICE)

        assert response.status_code == 400

    async def test_a_stranger_and_a_missing_account_look_alike(
        self, people, client: httpx2.AsyncClient
    ) -> None:
        group = await make(client)

        stranger, missing = [
            await client.patch(f"/groups/{group['id']}", json={"owner": owner}, headers=AS_ALICE)
            for owner in (3, 99)
        ]

        assert (stranger.status_code, stranger.text) == (missing.status_code, missing.text)


class TestDeleting:
    async def test_the_owner_deletes_it(self, people, client: httpx2.AsyncClient) -> None:
        group = await make(client)

        assert (await client.delete(f"/groups/{group['id']}", headers=AS_ALICE)).status_code == 204
        assert (await client.get(f"/groups/{group['id']}", headers=AS_ALICE)).status_code == 404

    async def test_an_administrator_who_does_not_own_it_cannot(
        self, people, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        group = await make(client)
        await join(session, group, "bob", role="admin")

        assert (await client.delete(f"/groups/{group['id']}", headers=AS_BOB)).status_code == 403

    async def test_everything_in_it_goes_too(
        self, people, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        """A row left pointing at a library that no longer exists is a foreign
        key that fails on the next backend that checks."""
        group = await make(client)
        library_id = await session.scalar(
            select(Library.id).where(
                Library.type == LibraryType.GROUP, Library.owner_id == group["id"]
            )
        )
        created = await client.post(
            f"/groups/{group['id']}/items",
            json=[{"itemType": "book", "title": "x", "tags": [{"tag": "read"}]}],
            headers=AS_ALICE,
        )
        assert created.json()["successful"]
        await client.post(
            f"/groups/{group['id']}/collections", json=[{"name": "Reading"}], headers=AS_ALICE
        )

        await client.delete(f"/groups/{group['id']}", headers=AS_ALICE)
        session.expire_all()

        for model in (Item, Collection, Tag, Group, GroupMember):
            column = model.library_id
            assert await session.scalar(select(column).where(column == library_id)) is None
        assert await session.get(Library, library_id) is None

    async def test_it_disappears_from_the_members_group_list(
        self, people, client: httpx2.AsyncClient, session: AsyncSession
    ) -> None:
        group = await make(client)
        await join(session, group, "bob")

        await client.delete(f"/groups/{group['id']}", headers=AS_ALICE)

        assert (await client.get("/users/2/groups", headers=AS_BOB)).json() == []
