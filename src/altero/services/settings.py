"""Reading and writing library settings."""

import json
from collections.abc import Iterable
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from altero.errors import InvalidInputError, NotFoundError
from altero.models import DeletedObjectType, Library, LibraryType, Setting
from altero.services import groups
from altero.services.auth import Access
from altero.services.deletions import forget_deletion, record_deletion
from altero.services.writes import check_object_version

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


async def save_setting(
    session: AsyncSession,
    library: Library,
    name: str,
    payload: Any,
    version: int,
    *,
    require_version: bool = False,
    permit: Access | None = None,
) -> Setting | None:
    """Create or replace one setting, returning ``None`` if it already held the value.

    The body is ``{"value": ...}``; anything JSON-encodable is accepted, since
    the server never interprets what a setting means. A value equal to the one
    stored is not written and the setting keeps its version, as upstream's
    ``Zotero_Setting::save`` does.

    A setting belongs to the library rather than to whoever wrote it -- tag
    colours are the one the desktop client uses -- so it follows the same rule
    as the collections and saved searches beside it.
    """
    if permit is not None:
        permit.require_change_structure()

    if not name or len(name) > MAX_NAME_LENGTH:
        raise InvalidInputError(f"Invalid setting name '{name}'")
    if not isinstance(payload, dict) or "value" not in payload:
        raise InvalidInputError(f"Invalid setting '{name}'")

    setting = await session.scalar(
        select(Setting).where(Setting.library_id == library.id, Setting.name == name)
    )
    if setting is None:
        setting = Setting(library_id=library.id, name=name)
        session.add(setting)
    else:
        check_object_version(setting.version, payload.get("version"), required=require_version)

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
) -> None:
    """Remove settings by name and record the deletions."""
    if permit is not None:
        permit.require_remove_structure()

    for name in names:
        setting = await session.scalar(
            select(Setting).where(Setting.library_id == library.id, Setting.name == name)
        )
        if setting is None:
            continue
        await session.delete(setting)
        await record_deletion(session, library, DeletedObjectType.SETTING, name, version)
