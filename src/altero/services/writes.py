"""Shared machinery for write requests.

Holds the three things every write endpoint needs: the library version counter,
the version preconditions, and the per-object result report that a multi-object
request answers with.
"""

import logging
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import set_committed_value

from altero.errors import (
    ConflictError,
    InvalidInputError,
    NotFoundError,
    PreconditionFailedError,
    PreconditionRequiredError,
    RequestTooLargeError,
)
from altero.models import Collection, Item, Library, SavedSearch, WriteToken
from altero.services import streaming

#: Largest number of objects one write request may carry.
MAX_OBJECTS = 50

#: How long a write token is remembered, per the documentation.
WRITE_TOKEN_LIFETIME_HOURS = 12

#: Length of a write token, which clients generate as 32 random characters.
WRITE_TOKEN_LENGTH = 32

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class WriteResults:
    """The per-object outcome of a multi-object write.

    The API answers ``200`` even when individual objects fail, so the caller
    inspects this report rather than the status code. ``success`` duplicates the
    keys from ``successful``; it is deprecated but still emitted in v3, and the
    desktop client is entitled to read either.
    """

    successful: dict[int, Any] = field(default_factory=dict)
    unchanged: dict[int, str] = field(default_factory=dict)
    failed: dict[int, dict[str, Any]] = field(default_factory=dict)

    def add_successful(self, index: int, obj: dict[str, Any]) -> None:
        self.successful[index] = obj

    def add_unchanged(self, index: int, key: str) -> None:
        self.unchanged[index] = key

    def add_failure(
        self, index: int, key: str, code: int, message: str, data: dict[str, str] | None = None
    ) -> None:
        entry: dict[str, Any] = {"code": code, "message": message}
        # A failure before a key was known is reported without one.
        if key:
            entry = {"key": key, **entry}
        # What the failure was about, when it was another object: the desktop
        # uploads a missing parent or collection named here and retries.
        if data:
            entry["data"] = data
        self.failed[index] = entry

    def report(self) -> dict[str, Any]:
        """Return the response body, with string indices as the API uses."""
        return {
            "successful": {str(i): obj for i, obj in self.successful.items()},
            "success": {str(i): obj["key"] for i, obj in self.successful.items()},
            "unchanged": {str(i): key for i, key in self.unchanged.items()},
            "failed": {str(i): entry for i, entry in self.failed.items()},
        }

    @property
    def any_succeeded(self) -> bool:
        return bool(self.successful)


async def lock_library(session: AsyncSession, library: Library) -> Library:
    """Take a row lock on ``library`` for the rest of the transaction.

    Writes to one library must not interleave: two requests that each read the
    version, add one and store the result would hand out the same version twice
    and lose one side's changes. Holding the lock from before the precondition
    check until commit makes a write request atomic with respect to the library.

    ``FOR UPDATE`` is emitted on backends that have it. SQLite has no row locks
    and drops it, and serializes writers only from a transaction's first write
    -- which, without the statement below, came after the precondition had been
    checked. Two requests from the same version then both passed it, and the
    second was applied over changes its client had never seen. Writing first
    takes the database's write lock before the version is read, waiting for
    any writer ahead as ``busy_timeout`` allows.
    """
    if session.get_bind().dialect.name == "sqlite":
        await session.execute(
            update(Library)
            .where(Library.id == library.id)
            .values(version=Library.version)
            .execution_options(synchronize_session=False)
        )
    locked = await session.scalar(
        select(Library)
        .where(Library.id == library.id)
        .with_for_update()
        # Without this the identity map would hand back the cached row, so the
        # lock would be held over a version read before it was taken.
        .execution_options(populate_existing=True)
    )
    return locked if locked is not None else library


async def bump_library_version(session: AsyncSession, library: Library) -> int:
    """Raise the library's version by one and return the new value.

    Every object written by the request is stamped with this, so one request
    produces exactly one new version no matter how many objects it touches. The
    increment is computed by the database rather than in Python, so it is right
    even without the row lock above.
    """
    version = await session.scalar(
        update(Library)
        .where(Library.id == library.id)
        .values(version=Library.version + 1)
        .returning(Library.version)
        .execution_options(synchronize_session=False)
    )
    if version is None:  # pragma: no cover - the library was just resolved
        raise NotFoundError("Library not found")

    # Keep the in-memory object in step with the row just changed, from the
    # value RETURNING already gave rather than by reading it again.
    set_committed_value(library, "version", version)

    # Noted rather than sent: the streaming API announces it once the
    # transaction commits, so a write that rolls back announces nothing.
    streaming.note_change(session.sync_session, library, version)
    return version


def parse_object_list(payload: Any) -> list[Any]:
    """Return the entries of a write request body.

    The body is an array even for one object, as upstream requires. An entry
    that is not an object fails on its own, in the report: see
    :func:`not_an_object`.
    """
    if not isinstance(payload, list):
        raise InvalidInputError("Uploaded data must be a JSON array")
    if len(payload) > MAX_OBJECTS:
        raise RequestTooLargeError(f"Cannot process more than {MAX_OBJECTS} objects at a time")
    return payload


def not_an_object(index: int, object_type: str) -> InvalidInputError:
    """The refusal of a batch entry that is not a JSON object, in upstream's words."""
    return InvalidInputError(
        f"Invalid value for index {index} in uploaded data; expected JSON {object_type} object"
    )


def parse_version_header(value: str | None) -> int | None:
    """Return the ``If-Unmodified-Since-Version`` value, if the client sent one."""
    if value is None:
        return None
    try:
        return int(value)
    except ValueError:
        raise InvalidInputError("Invalid If-Unmodified-Since-Version value") from None


def editable(payload: dict[str, Any]) -> dict[str, Any]:
    """Return the object a write carries, out of a whole response envelope.

    A client may send back what a read returned, ``{key, version, library,
    links, meta, data}``; upstream's ``extractEditableJSON`` writes its
    ``data``, and so does this.
    """
    data = payload.get("data")
    if isinstance(data, dict):
        payload = data
    if payload.get("version") is None:
        return payload
    return {**payload, "version": stated_version(payload["version"])}


def stated_version(value: Any) -> int | None:
    """Return the version an object states, also when it is written as text.

    Upstream takes whatever PHP calls numeric, so ``"123"`` is a version, and
    refuses anything else as the request's mistake rather than as a version
    that is out of date.
    """
    if value is None or (isinstance(value, int) and not isinstance(value, bool)):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and re.fullmatch(r"\s*[0-9]{1,18}\s*", value, re.ASCII):
        return int(value)
    raise InvalidInputError("'version' must be an integer")


def check_stated_key(payload: dict[str, Any], key: str, object_type: str) -> None:
    """Refuse a body that names another object than the address it is sent to.

    Written to the address, it would put one object's content over another's.
    """
    stated = payload.get("key")
    if stated and stated != key:
        raise ConflictError(f"'key' property in JSON does not match {object_type} key of request")


def with_stated_version(payload: dict[str, Any], header: int | None) -> dict[str, Any]:
    """Return a single object's body with the version its write states.

    The version may come from ``If-Unmodified-Since-Version`` or from the
    body's own ``version``. Given both, they have to agree, as upstream
    requires: a write naming two versions does not say which it means.
    """
    if header is None:
        return payload
    stated = payload.get("version")
    if stated is not None and str(stated) != str(header):
        raise InvalidInputError(
            "If-Unmodified-Since-Version value does not match JSON 'version' property "
            f"({header} != {stated})"
        )
    return {**payload, "version": header}


def check_library_version(library: Library, expected: int | None, *, required: bool) -> None:
    """Fail unless the library is still at the version the client last saw.

    Args:
        expected: The value of ``If-Unmodified-Since-Version``, if supplied.
        required: Whether its absence is itself an error, which it is for
            most deletes.
    """
    if expected is None:
        if required:
            raise PreconditionRequiredError("If-Unmodified-Since-Version not provided")
        return

    if library.version > expected:
        raise PreconditionFailedError(
            "Library has been modified since specified version "
            f"(expected {expected}, found {library.version})"
        )

    if expected > library.version:
        # Upstream cannot produce this: its counter only moves forward for the
        # life of the database, so no client can hold a version that was never
        # issued. Here it means the library was recreated while a client kept
        # its sync state, and the client is about to refuse the response it gets
        # with "_libraryStorageVersion cannot decrease" and retry forever. The
        # answer has to stay what upstream sends, so the diagnosis goes here.
        logger.warning(
            "Client claims version %d of library %s/%d, which is at %d. A version "
            "this server never issued usually means the database was recreated; "
            "the client cannot sync or reset itself out of this. See 'After "
            "recreating the database' in docs/administration.md.",
            expected,
            library.type.value,
            library.owner_id,
            library.version,
        )


def check_object_version(
    current: int,
    supplied: int | None,
    *,
    required: bool = True,
    object_type: str = "item",
) -> None:
    """Fail when ``supplied`` is older than the object's stored version.

    A key-based write must state which version it is replacing, either through
    the header or the object's own ``version`` property; ``0`` means "create
    this, it should not exist yet".

    The dataserver accepts higher versions: after an unchanged upload, Desktop
    can cache the response's library version instead of the object's version.

    Args:
        object_type: What the refusal calls the object, as upstream names it:
            ``item``, ``collection``, ``search`` or ``setting``.
    """
    if supplied is None:
        if required:
            raise PreconditionRequiredError(
                "Either If-Unmodified-Since-Version or object version property "
                "must be provided for key-based writes"
            )
        return

    if current == 0 and isinstance(supplied, int) and supplied > 0:
        raise NotFoundError(
            f"{object_type.capitalize()} doesn't exist (expected version {supplied}; use 0 instead)"
        )

    if not isinstance(supplied, int) or supplied < current:
        raise PreconditionFailedError(
            f"{object_type.capitalize()} has been modified since specified version "
            f"(expected {supplied}, found {current})",
            version=current,
        )


async def check_missing_object(
    session: AsyncSession,
    library: Library,
    model: type[Item | Collection | SavedSearch],
    key: str,
    stated: Any,
    *,
    patch: bool,
    object_type: str,
) -> None:
    """Refuse a write addressed to a key that names nothing, unless it creates.

    Upstream's ``checkSingleObjectWriteVersion`` for a missing object: a
    version above 0 expected the object to be there, which is a 412, and a
    ``PATCH`` stating no version does not say it means to create, which is a
    404. Version 0, or a ``PUT`` without one, goes on to create the object.
    A batch says the same with a 404 per object, in its own words.

    Args:
        stated: The version the write states, from the header or the body.
        patch: Whether the write is a ``PATCH``.
        object_type: What the refusal calls the object: ``item``,
            ``collection`` or ``search``.
    """
    found = await session.scalar(
        select(model.id).where(model.library_id == library.id, model.key == key)
    )
    if found is not None:
        return
    name = object_type.capitalize()
    if patch and stated is None:
        raise NotFoundError(
            f"{name} not found (to create, use If-Unmodified-Since-Version: 0, "
            "JSON 'version' 0, or PUT method)"
        )
    if isinstance(stated, int) and not isinstance(stated, bool) and stated > 0:
        raise PreconditionFailedError(f"{name} not found (expected version {stated})")


async def claim_write_token(
    session: AsyncSession,
    library: Library,
    token: str | None,
) -> None:
    """Claim a ``Zotero-Write-Token``, rejecting one already used.

    Tokens let a client retry a request whose outcome it never saw without the
    objects being created twice. Claiming by insert rather than by looking first
    and inserting later closes the window in which two copies of the same
    request both find the token absent: the unique constraint decides, so the
    outcome does not depend on timing.

    The row is written inside this request's transaction, so a request that ends
    in a rollback releases the token as well — which is what makes a retry of a
    failed request work.
    """
    if token is None:
        return
    if len(token) != WRITE_TOKEN_LENGTH:
        raise InvalidInputError("Invalid Zotero-Write-Token value")

    # Tokens are only worth remembering for as long as a client might retry.
    # Clearing the expired ones here keeps the table bounded without a
    # scheduled job. Only this library's: the caller holds its lock until the
    # commit, and deleting another library's rows would make that library's
    # writers wait on their row locks for as long.
    cutoff = datetime.now(UTC).replace(tzinfo=None) - timedelta(hours=WRITE_TOKEN_LIFETIME_HOURS)
    await session.execute(
        delete(WriteToken).where(WriteToken.library_id == library.id, WriteToken.created < cutoff)
    )

    try:
        async with session.begin_nested():
            session.add(
                WriteToken(
                    library_id=library.id,
                    token=token,
                    created=datetime.now(UTC).replace(tzinfo=None),
                )
            )
            await session.flush()
    except IntegrityError:
        raise PreconditionFailedError("Write token already used") from None
