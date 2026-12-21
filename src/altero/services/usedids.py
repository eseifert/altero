"""Keeping the id of a deleted account or group from being given out again.

An id is how clients, exported items and an application signed in through altero
know somebody. The next one is the highest in use plus one, so deleting the
newest account handed its id, and whatever was still filed under it, to whoever
came next. What is deleted is therefore remembered: only the highest, since
nothing below it is ever given out.
"""

from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from altero.models import InstanceSetting

Kind = Literal["user", "group"]


def _name(kind: Kind) -> str:
    return f"highestDeleted{kind.capitalize()}Id"


async def highest(session: AsyncSession, kind: Kind) -> int:
    """Return the highest id a deleted ``kind`` had, or zero."""
    row = await session.get(InstanceSetting, _name(kind))
    return int(row.value) if row is not None else 0


async def remember(session: AsyncSession, kind: Kind, used: int) -> None:
    """Record that ``used`` is being deleted. The caller commits."""
    row = await session.get(InstanceSetting, _name(kind))
    if row is None:
        session.add(InstanceSetting(name=_name(kind), value=str(used)))
    elif int(row.value) < used:
        row.value = str(used)
