"""Reading and writing library settings."""

from collections.abc import Iterable, Sequence
from typing import Any

import esjson as json
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from altero.db import chunked
from altero.errors import InvalidInputError, NotFoundError, PreconditionFailedError
from altero.models import DeletedObjectType, GroupMember, Library, LibraryType, Setting
from altero.services import groups
from altero.services.auth import Access
from altero.services.deletions import forget_deletion, record_deletion
from altero.services.writes import check_object_version, stated_version

#: Longest a setting name may be, matching the column the dataserver uses.
MAX_NAME_LENGTH = 60


#: Settings only a group's administrators may change, as upstream lists them
#: (``Zotero_Settings::$adminOnlySettings``): how attachment files are renamed
#: is the group's policy, and the desktop hides the control from members.
ADMIN_ONLY = frozenset({"attachmentRenameTemplate", "autoRenameFiles", "autoRenameFilesFileTypes"})


async def withheld(
    session: AsyncSession, library: Library, user_id: int | None, names: Iterable[str]
) -> list[str]:
    """Return those of ``names`` that ``user_id`` may not change in ``library``.

    Nothing outside a group library, and nothing for one of its administrators.
    """
    wanted = [name for name in names if name in ADMIN_ONLY]
    if not wanted or library.type is not LibraryType.GROUP:
        return []
    member = await groups.membership(session, library, user_id) if user_id is not None else None
    if member is not None and member.role == "admin":
        return []
    return wanted


async def get_setting(
    session: AsyncSession, library: Library, name: str, *, permit: Access | None = None
) -> Setting:
    """Return one setting by name.

    A confined credential finds none. See :func:`list_settings`.
    """
    if permit is not None and permit.collections is not None:
        raise NotFoundError("Setting not found")

    setting = await session.scalar(
        select(Setting).where(Setting.library_id == library.id, Setting.name == name)
    )
    if setting is None:
        raise NotFoundError("Setting not found")
    return setting


async def list_settings(
    session: AsyncSession, library: Library, since: int = 0, *, permit: Access | None = None
) -> list[Setting]:
    """Return the library's settings, optionally only those newer than ``since``.

    A credential confined to some collections sees none. A setting is the
    library's -- tag colours, the feed list, what the client shows -- and none
    of it belongs to a collection, so there is no part of it a grant to one
    collection has been given.
    """
    if permit is not None and permit.collections is not None:
        return []

    statement = select(Setting).where(Setting.library_id == library.id)
    if since:
        statement = statement.where(Setting.version > since)
    return list(await session.scalars(statement.order_by(Setting.name)))


def render(setting: Setting) -> dict[str, Any]:
    """Return the JSON form of one setting."""
    return {"value": json.loads(setting.value), "version": setting.version}


def render_all(settings: list[Setting]) -> dict[str, Any]:
    """Return the JSON form of a whole collection of settings, keyed by name."""
    return {setting.name: render(setting) for setting in settings}


#: Longest a value may be, in characters of its JSON: ``$MAX_VALUE_LENGTH``.
MAX_VALUE_LENGTH = 30000

#: What each setting upstream knows holds, by the part of its name before any
#: library and item key. A name upstream does not know is accepted with any
#: value: a desktop release can add one before this server learns it, and
#: refusing it would stop that client's sync.
_KINDS = {
    "feeds": "object",
    "lastReadAloudPosition": "object",
    "readerCustomThemes": "array",
    "tagColors": "array",
    "lastRead": "integer",
    "autoRenameFiles": "boolean",
    "lastPageIndex": "page",
    "attachmentRenameTemplate": "string",
    "autoRenameFilesFileTypes": "string",
}


def check_value(name: str, value: Any, library_type: LibraryType) -> None:
    """Refuse a value upstream's ``checkSettingValue`` would refuse."""
    text = value if isinstance(value, str) else json.dumps(value)
    if len(text) > MAX_VALUE_LENGTH:
        raise InvalidInputError(f"'value' cannot be longer than {MAX_VALUE_LENGTH} characters")
    base = name.split("_", 1)[0]
    if base in ("lastPageIndex", "lastRead") and "_" in name and library_type != LibraryType.USER:
        raise InvalidInputError(f"{base} can only be set in user library")
    kind = _KINDS.get(base)
    integer = isinstance(value, int) and not isinstance(value, bool)
    if kind == "object" and not isinstance(value, dict):
        raise InvalidInputError("'value' must be an object")
    if kind == "array":
        if not isinstance(value, list):
            raise InvalidInputError("'value' must be an array")
        if not value:
            raise InvalidInputError("'value' array cannot be empty")
    if kind == "integer" and not integer:
        raise InvalidInputError("'value' must be an integer")
    if kind == "boolean" and not isinstance(value, bool):
        raise InvalidInputError("'value' must be a boolean")
    if kind == "page":
        if not (integer or isinstance(value, str | float)) or isinstance(value, bool):
            raise InvalidInputError("'value' must be an integer, string, or decimal")
        if isinstance(value, float):
            # A snapshot's scroll position, as a percentage to one place.
            if not 0 <= value <= 100:
                raise InvalidInputError("Decimal value must be between 0 and 100")
            if value != round(value, 1):
                raise InvalidInputError("Decimal value must be to one decimal place")
        if value == "":
            raise InvalidInputError("'value' cannot be empty")
    if kind == "string":
        if not isinstance(value, str):
            raise InvalidInputError("'value' must be a string")
        if value == "":
            raise InvalidInputError("'value' cannot be empty")


async def save_setting(
    session: AsyncSession,
    library: Library,
    name: str,
    payload: Any,
    version: int,
    *,
    require_version: bool = False,
    permit: Access | None = None,
    single: bool = False,
) -> Setting | None:
    """Create or replace one setting, returning ``None`` if it already held the value.

    The body is ``{"value": ...}``; anything JSON-encodable is accepted, since
    the server never interprets what a setting means. A value equal to the one
    stored is not written and the setting keeps its version, as upstream's
    ``Zotero_Setting::save`` does.

    A setting belongs to the library rather than to whoever wrote it -- tag
    colours are the one the desktop client uses -- so it follows the same rule
    as the collections and saved searches beside it.

    Args:
        single: Whether the setting is written on its own, by ``PUT``. A
            version given for a setting never stored is refused either way,
            as upstream refuses it: 412 on its own, 404 in a batch.
    """
    if permit is not None:
        permit.require_change_structure()

    if not name or len(name) > MAX_NAME_LENGTH:
        raise InvalidInputError(f"Invalid setting name '{name}'")
    if not isinstance(payload, dict) or "value" not in payload:
        raise InvalidInputError(f"Invalid setting '{name}'")
    if payload["value"] is None:
        raise InvalidInputError("'value' property not provided")
    for property_name in payload:
        if property_name not in ("value", "version"):
            raise InvalidInputError(f"Invalid property '{property_name}'")
    supplied = stated_version(payload.get("version"))
    check_value(name, payload["value"], library.type)

    setting = await session.scalar(
        select(Setting).where(Setting.library_id == library.id, Setting.name == name)
    )
    if setting is None:
        if single and supplied is not None and supplied > 0:
            raise PreconditionFailedError(f"Setting not found (expected version {supplied})")
        check_object_version(0, supplied, required=False, object_type="setting")
        setting = Setting(library_id=library.id, name=name)
        session.add(setting)
    else:
        check_object_version(
            setting.version, supplied, required=require_version, object_type="setting"
        )

    try:
        value = json.dumps(payload["value"])
    except TypeError, ValueError:
        raise InvalidInputError(f"Value of setting '{name}' is not JSON") from None

    if setting.value is not None and _same(json.loads(setting.value), payload["value"]):
        return None

    setting.value = value
    setting.version = version
    await session.flush()
    await forget_deletion(session, library, DeletedObjectType.SETTING, name)
    return setting


def _same(stored: Any, sent: Any) -> bool:
    """Whether ``sent`` is the value already stored, by upstream's comparison.

    `Zotero_Setting::__set` compares an array or object with ``!=`` and
    anything else with ``!==``: a list or a mapping is the same if its contents
    are, while a scalar must also be of the same type, so 3 and 3.0 differ.
    """
    if isinstance(stored, (list, dict)) or isinstance(sent, (list, dict)):
        return bool(stored == sent)
    return type(stored) is type(sent) and stored == sent


async def delete_settings(
    session: AsyncSession,
    library: Library,
    names: list[str],
    version: int,
    *,
    permit: Access | None = None,
) -> bool:
    """Remove settings by name, record the deletions, and say whether any was there."""
    if permit is not None:
        permit.require_remove_structure()

    removed = False
    for name in names:
        setting = await session.scalar(
            select(Setting).where(Setting.library_id == library.id, Setting.name == name)
        )
        if setting is None:
            continue
        await session.delete(setting)
        await record_deletion(session, library, DeletedObjectType.SETTING, name, version)
        removed = True
    return removed


async def forget_pages(session: AsyncSession, library: Library, keys: Sequence[str]) -> None:
    """Delete the ``lastPageIndex`` settings of the file attachments ``keys``.

    The page a reader was on is kept in that reader's own library, so for a
    group attachment it is in every member's: ``lastPageIndex_g<group>_<key>``
    beside ``lastPageIndex_u_<key>`` for a personal one. Upstream's
    ``Zotero_DataObjects::delete`` removes them with the attachment, recording
    no deletion and moving no library's version; the desktop that deleted the
    attachment clears its own copy, and other clients keep theirs, as they
    would upstream.
    """
    if library.type is LibraryType.GROUP:
        members = select(GroupMember.user_id).where(GroupMember.library_id == library.id)
        owners = select(Library.id).where(
            Library.type == LibraryType.USER, Library.owner_id.in_(members)
        )
        prefix = f"lastPageIndex_g{library.owner_id}_"
    else:
        owners = select(Library.id).where(Library.id == library.id)
        prefix = "lastPageIndex_u_"
    # In chunks: emptying a trash can remove thousands of attachments at once.
    for chunk in chunked([prefix + key for key in keys]):
        await session.execute(
            delete(Setting).where(Setting.library_id.in_(owners), Setting.name.in_(chunk))
        )
