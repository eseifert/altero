"""What an orchestrator needs to know before it routes traffic here.

A process that accepts connections is not the same as a server that can answer
them: without the database there is nothing to serve, and an instance that says
otherwise gets sent work it will only fail. The check is therefore a real query,
not a constant.
"""

from typing import Any

import esjson
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from altero import API_VERSION, __version__
from altero.itemschema import get_schema


async def migration_revision(session: AsyncSession) -> str | None:
    """Return the Alembic revision this database is stamped with.

    ``None`` when nothing stamped it -- a database built by ``create_all()``,
    as the test suite does, or one that predates migrations. Reporting the
    absence is more use than inventing a revision, because "which migration is
    this instance on" is the question asked during an upgrade.
    """
    try:
        return await session.scalar(
            select(text("version_num")).select_from(text("alembic_version"))
        )
    except SQLAlchemyError:
        # On PostgreSQL the failed statement aborts the transaction, and the
        # session is shared: at startup the store-layout check runs next, and
        # every statement of it failed until this was rolled back.
        await session.rollback()
        return None


#: The Alembic revision this release's models are written against. Kept here,
#: and checked against the migrations by the test suite, because an installed
#: wheel carries no migrations to read it from.
SCHEMA_REVISION = "b71c5e0a94d3"


async def schema_problem(session: AsyncSession) -> str | None:
    """Return why this database cannot be served from, or ``None`` if it can.

    A database stamped with another revision is either an upgrade that was not
    migrated -- every request touching a new column would fail with a 500 --
    or one migrated past this release by a newer altero. Neither can be served
    from correctly, so the server is better not started at all. One that nothing
    stamped, as ``create_all`` makes, is left to its maker.
    """
    revision = await migration_revision(session)
    if revision is None or revision == SCHEMA_REVISION:
        return None
    return (
        f"The database is at migration {revision}, but this altero needs "
        f"{SCHEMA_REVISION}. Back up the database, then run `alembic upgrade head` "
        "from this release (the container image does so when it starts)."
    )


async def check(session: AsyncSession) -> dict[str, Any]:
    """Return the readiness report, or raise if the database cannot answer."""
    # Cheapest statement that still proves a connection was opened and used.
    await session.execute(text("SELECT 1"))

    return {
        "status": "ok",
        "version": __version__,
        "apiVersion": API_VERSION,
        "schemaVersion": get_schema().version,
        "revision": await migration_revision(session),
        # esjson falls back to the standard library, silently, when its native
        # library cannot load; the probe says which one this process runs.
        "jsonBackend": "native" if esjson.NATIVE else "fallback",
    }
