"""Provisioning users, libraries and API keys."""

from datetime import datetime

import pytest
from fastapi import FastAPI
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from altero.db import Base
from altero.errors import InvalidInputError, NotFoundError
from altero.keys import API_KEY_ALPHABET, API_KEY_LENGTH, generate_api_key
from altero.models import (
    CollectionShare,
    EmailFactor,
    Library,
    LibraryType,
    PasswordReset,
    TotpCredential,
    User,
)
from altero.services import account, admin, groups, login, writes
from altero.services.auth import get_library
from tests.factories import make_collection


class TestApiKeyGeneration:
    def test_a_generated_key_has_the_documented_shape(self) -> None:
        for _ in range(50):
            key = generate_api_key()
            assert len(key) == API_KEY_LENGTH
            assert set(key) <= set(API_KEY_ALPHABET)

    def test_generated_keys_differ(self) -> None:
        assert len({generate_api_key() for _ in range(50)}) == 50


class TestUsers:
    async def test_a_user_gets_a_personal_library(self, session: AsyncSession) -> None:
        user = await admin.create_user(session, username="octocat", display_name="Mona")

        library = await get_library(session, LibraryType.USER, user.id)

        assert user.username == "octocat"
        assert library.owner_id == user.id
        assert library.version == 0

    async def test_user_ids_are_assigned_in_sequence(self, session: AsyncSession) -> None:
        first = await admin.create_user(session, username="one")
        second = await admin.create_user(session, username="two")

        assert second.id > first.id

    async def test_an_explicit_id_is_honoured(self, session: AsyncSession) -> None:
        user = await admin.create_user(session, username="octocat", user_id=5000)

        assert user.id == 5000

    async def test_a_duplicate_username_is_rejected(self, session: AsyncSession) -> None:
        await admin.create_user(session, username="octocat")

        with pytest.raises(InvalidInputError, match="already exists"):
            await admin.create_user(session, username="octocat")

    async def test_an_id_taken_meanwhile_is_not_the_end_of_it(
        self, session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Two people registering at once were given the same id, and one a 500."""
        first = await admin.create_user(session, username="one")
        next_user_id = admin._next_user_id
        taken = first.id
        given = [taken]

        async def once_too_late(session: AsyncSession) -> int:
            return given.pop() if given else await next_user_id(session)

        monkeypatch.setattr(admin, "_next_user_id", once_too_late)
        second = await admin.create_user(session, username="two", email="two@example.org")

        assert not given
        assert second.id == taken + 1
        with pytest.raises(InvalidInputError, match="already registered"):
            await admin.create_user(session, username="three", email="two@example.org")

    async def test_a_deleted_id_is_never_given_out_again(self, session: AsyncSession) -> None:
        """Whoever came next was taken for the account that had gone."""
        owner = await admin.create_user(session, username="owner")
        gone = await admin.create_user(session, username="gone")
        used = gone.id
        await admin.delete_user(session, gone)

        assert (await admin.create_user(session, username="next")).id == used + 1

        library = await admin.create_group(session, name="One", owner_username="owner")
        used = library.owner_id
        await groups.delete_group(session, library)
        await session.commit()

        again = await admin.create_group(session, name="Two", owner_username="owner")
        assert again.owner_id == used + 1
        assert owner.id

    async def test_an_account_can_be_deleted_whatever_it_left_behind(
        self, session: AsyncSession
    ) -> None:
        """An unused reset link was enough to fail it with a 500."""
        await admin.create_user(session, username="owner")
        user = await admin.create_user(session, username="gone")
        library = await admin.create_group(session, name="Group", owner_username="owner")
        await groups.add_member(session, library, user, role="admin")
        collection = await make_collection(session, library, key="COLL2345", name="Shared")
        later = datetime(2100, 1, 1)
        session.add_all(
            [
                PasswordReset(token_hash="a", user_id=user.id, expires=later),
                EmailFactor(user_id=user.id),
                CollectionShare(
                    library_id=library.id,
                    collection_id=collection.id,
                    created_by_user_id=user.id,
                    token="b",
                    created=datetime(2026, 1, 1),
                ),
            ]
        )
        await session.commit()

        await admin.delete_user(session, user)

        assert await session.scalar(select(User).where(User.username == "gone")) is None
        assert await session.scalar(select(CollectionShare)) is None

    def test_every_reference_to_an_account_is_one_deleting_it_knows(self) -> None:
        """One added here needs deleting in ``delete_user``, or ``ondelete``."""
        left_to_us = {
            table.name
            for table in Base.metadata.tables.values()
            for key in table.foreign_keys
            if key.target_fullname == "users.id" and key.ondelete is None
        }

        assert left_to_us == {
            "api_keys",
            "collection_shares",
            "email_factors",
            "email_verifications",
            "group_members",
            "groups",  # refused while the account owns one
            "invitations",
            "notifications",
            "password_resets",
            "totp_credentials",
            "web_sessions",
        }

    async def test_an_empty_username_is_rejected(self, session: AsyncSession) -> None:
        with pytest.raises(InvalidInputError):
            await admin.create_user(session, username="")


class TestApiKeys:
    async def test_a_key_is_issued_for_a_user(self, session: AsyncSession) -> None:
        user = await admin.create_user(session, username="octocat")

        key = await admin.create_api_key(session, username="octocat", name="laptop")

        assert key.user_id == user.id
        assert key.name == "laptop"
        assert len(key.key) == API_KEY_LENGTH

    async def test_permissions_are_settable(self, session: AsyncSession) -> None:
        await admin.create_user(session, username="octocat")

        key = await admin.create_api_key(session, username="octocat", name="read-only", write=False)

        assert key.library_read
        assert not key.library_write

    async def test_a_key_for_an_unknown_user_is_rejected(self, session: AsyncSession) -> None:
        with pytest.raises(NotFoundError):
            await admin.create_api_key(session, username="nobody", name="x")

    async def test_keys_can_be_listed(self, session: AsyncSession) -> None:
        await admin.create_user(session, username="octocat")
        await admin.create_api_key(session, username="octocat", name="one")
        await admin.create_api_key(session, username="octocat", name="two")

        listed = await admin.list_api_keys(session)

        assert sorted(key.name for key in listed) == ["one", "two"]

    async def test_a_key_can_be_revoked(self, session: AsyncSession) -> None:
        await admin.create_user(session, username="octocat")
        key = await admin.create_api_key(session, username="octocat", name="one")

        await admin.revoke_api_key(session, key.key)

        assert await admin.list_api_keys(session) == []

    async def test_a_key_a_client_linked_with_can_be_revoked(self, session: AsyncSession) -> None:
        """The completed login session pointing at the key must not block it.

        Every key a desktop client holds was handed out by that handshake, so
        this is the ordinary case rather than an edge one, on the command line
        as much as on ``DELETE /keys/current``.
        """
        await admin.create_user(session, username="octocat")
        key = await admin.create_api_key(session, username="octocat", name="Zotero")
        session_token = (await login.start_session(session)).token
        await login.approve_session(session, session_token, key)

        await admin.revoke_api_key(session, key.key)

        assert await admin.list_api_keys(session) == []

    async def test_revoking_an_unknown_key_is_rejected(self, session: AsyncSession) -> None:
        with pytest.raises(NotFoundError):
            await admin.revoke_api_key(session, "nosuchkey")


class TestLibraryVersion:
    """Lifting a library's counter over what its clients already remember.

    A client refuses to move its stored library version backwards, so a library
    recreated from an empty database — or restored from an export — locks out
    every client that synced against the original. Raising the counter past
    theirs is the way back, and the reason the version may only ever go up.
    """

    async def test_the_version_can_be_raised(self, session: AsyncSession) -> None:
        user = await admin.create_user(session, username="octocat")

        library = await admin.set_library_version(
            session, library_type=LibraryType.USER, owner_id=user.id, version=100
        )

        assert library.version == 100
        assert (await get_library(session, LibraryType.USER, user.id)).version == 100

    async def test_a_version_postgresql_cannot_store_is_refused(
        self, session: AsyncSession
    ) -> None:
        """SQLite stored it, after which no export reached PostgreSQL."""
        user = await admin.create_user(session, username="octocat")

        with pytest.raises(InvalidInputError, match="cannot be higher than 2147483647"):
            await admin.set_library_version(
                session, library_type=LibraryType.USER, owner_id=user.id, version=2**31
            )
        library = await admin.set_library_version(
            session, library_type=LibraryType.USER, owner_id=user.id, version=2**31 - 1
        )

        assert library.version == 2**31 - 1

    async def test_lowering_the_version_is_refused(self, session: AsyncSession) -> None:
        user = await admin.create_user(session, username="octocat")
        await admin.set_library_version(
            session, library_type=LibraryType.USER, owner_id=user.id, version=100
        )

        with pytest.raises(InvalidInputError, match="cannot be lowered"):
            await admin.set_library_version(
                session, library_type=LibraryType.USER, owner_id=user.id, version=99
            )

        assert (await get_library(session, LibraryType.USER, user.id)).version == 100

    async def test_a_write_committed_meanwhile_is_not_lowered_back(
        self, session: AsyncSession, app: FastAPI, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Checked against the version read before the lock, a write that
        committed in between was lowered back under its clients."""
        user = await admin.create_user(session, username="octocat")
        lock = writes.lock_library

        async def written_meanwhile(session: AsyncSession, library: Library) -> Library:
            async with app.state.database.session_factory() as other:
                await other.execute(
                    update(Library).where(Library.id == library.id).values(version=50)
                )
                await other.commit()
            return await lock(session, library)

        monkeypatch.setattr(writes, "lock_library", written_meanwhile)

        with pytest.raises(InvalidInputError, match="cannot be lowered"):
            await admin.set_library_version(
                session, library_type=LibraryType.USER, owner_id=user.id, version=10
            )

    async def test_the_current_version_is_accepted(self, session: AsyncSession) -> None:
        user = await admin.create_user(session, username="octocat")

        library = await admin.set_library_version(
            session, library_type=LibraryType.USER, owner_id=user.id, version=0
        )

        assert library.version == 0

    async def test_a_group_library_can_be_raised(self, session: AsyncSession) -> None:
        await admin.create_user(session, username="octocat")
        group = await admin.create_group(session, name="Research", owner_username="octocat")

        library = await admin.set_library_version(
            session, library_type=LibraryType.GROUP, owner_id=group.owner_id, version=42
        )

        assert library.version == 42

    async def test_an_unknown_library_is_rejected(self, session: AsyncSession) -> None:
        with pytest.raises(NotFoundError):
            await admin.set_library_version(
                session, library_type=LibraryType.USER, owner_id=999, version=1
            )


class TestGroups:
    async def test_a_group_library_is_created_with_its_owner_as_member(
        self, session: AsyncSession
    ) -> None:
        owner = await admin.create_user(session, username="octocat")

        library = await admin.create_group(session, name="Research", owner_username="octocat")

        assert library.type is LibraryType.GROUP
        assert library.name == "Research"
        members = await admin.list_group_members(session, library)
        assert [(m.user_id, m.role) for m in members] == [(owner.id, "admin")]

    async def test_a_member_can_be_added(self, session: AsyncSession) -> None:
        await admin.create_user(session, username="octocat")
        other = await admin.create_user(session, username="other")
        library = await admin.create_group(session, name="Research", owner_username="octocat")

        await admin.add_group_member(session, library, username="other")

        members = await admin.list_group_members(session, library)
        assert other.id in {m.user_id for m in members}


async def test_the_operator_can_take_lost_factors_off_an_account(session: AsyncSession) -> None:
    """The account cannot: it is asked for one before it may remove it."""
    user = await admin.create_user(session, username="ada")
    session.add(TotpCredential(user_id=user.id, secret="JBSWY3DPEHPK3PXP", confirmed=True))
    session.add(EmailFactor(user_id=user.id))
    await session.commit()

    assert await account.remove_factors(session, user)

    assert await session.get(TotpCredential, user.id) is None
    assert await session.get(EmailFactor, user.id) is None
    assert not await account.remove_factors(session, user)
