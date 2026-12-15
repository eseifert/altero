"""Sort dates by the date they were read as

Revision ID: cfdf951b0412
Revises: 9d6d05e2566f
Create Date: 2026-12-15 07:31:29.308760

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from altero.services.itemdata import sort_date_sql

# revision identifiers, used by Alembic.
revision: str = "cfdf951b0412"
down_revision: str | Sequence[str] | None = "9d6d05e2566f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Rows read and written at a time, so a large library is not held in memory.
BATCH = 10_000


def upgrade() -> None:
    """Upgrade schema.

    The column is derived from ``sort_date``, which already holds every item's
    date as written, so it is filled from there: by the application's own
    parser, as the write path fills it, since nothing short of that parser
    reads a date the way upstream does.
    """
    with op.batch_alter_table("items", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("sort_date_sql", sa.String(length=10), server_default="", nullable=False)
        )
        batch_op.create_index(
            "ix_items_library_sort_date_sql", ["library_id", "sort_date_sql"], unique=False
        )

    items = sa.table(
        "items",
        sa.column("id", sa.Integer),
        sa.column("sort_date", sa.Text),
        sa.column("sort_date_sql", sa.String),
    )
    connection = op.get_bind()
    last = 0
    while True:
        rows = connection.execute(
            sa.select(items.c.id, items.c.sort_date)
            .where(items.c.id > last, items.c.sort_date != "")
            .order_by(items.c.id)
            .limit(BATCH)
        ).all()
        if not rows:
            break
        connection.execute(
            items.update()
            .where(items.c.id == sa.bindparam("row_id"))
            .values(sort_date_sql=sa.bindparam("value")),
            [{"row_id": row_id, "value": sort_date_sql(raw)} for row_id, raw in rows],
        )
        last = rows[-1][0]


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("items", schema=None) as batch_op:
        batch_op.drop_index("ix_items_library_sort_date_sql")
        batch_op.drop_column("sort_date_sql")
