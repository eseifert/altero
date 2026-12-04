"""Drop deletion records of items, collections and searches that exist again.

Earlier releases kept a key in ``/deleted`` when a client created it again, so a
client that synced afterwards could erase the object it had just downloaded.
The records go, and each such object takes a new library version so that a
client which already erased it downloads it once more.

Revision ID: 7e2c3d84b07f
Revises: 9f3a72c8d641
"""

import sqlalchemy as sa
from alembic import op

revision = "7e2c3d84b07f"
down_revision = "9f3a72c8d641"
branch_labels = None
depends_on = None

TABLES = {"item": "items", "collection": "collections", "search": "searches"}


def _stale(table: str) -> str:
    return (
        f"EXISTS (SELECT 1 FROM {table} AS t WHERE t.library_id = deleted_objects.library_id"
        " AND t.key = deleted_objects.key)"
    )


def upgrade() -> None:
    bind = op.get_bind()
    stale = " OR ".join(
        f"(deleted_objects.object_type = '{kind}' AND {_stale(table)})"
        for kind, table in TABLES.items()
    )
    libraries = bind.execute(
        sa.text(f"SELECT DISTINCT library_id FROM deleted_objects WHERE {stale}")
    ).scalars()
    for library_id in list(libraries):
        # One new version for the library, as one change would take.
        bind.execute(
            sa.text("UPDATE libraries SET version = version + 1 WHERE id = :id"), {"id": library_id}
        )
        version = bind.execute(
            sa.text("SELECT version FROM libraries WHERE id = :id"), {"id": library_id}
        ).scalar_one()
        for kind, table in TABLES.items():
            bind.execute(
                sa.text(
                    f"UPDATE {table} SET version = :version WHERE library_id = :id AND key IN"
                    " (SELECT key FROM deleted_objects"
                    " WHERE library_id = :id AND object_type = :kind)"
                ),
                {"version": version, "id": library_id, "kind": kind},
            )
    bind.execute(sa.text(f"DELETE FROM deleted_objects WHERE {stale}"))


def downgrade() -> None:
    # The records were wrong; there is nothing to put back.
    pass
