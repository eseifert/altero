"""Keep who created a deleted group item

Revision ID: 9d6d05e2566f
Revises: ff9aa49ca482
Create Date: 2026-12-15 05:04:04.566330

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "9d6d05e2566f"
down_revision: str | Sequence[str] | None = "ff9aa49ca482"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema.

    Nullable: deletions recorded before this were recorded without a creator,
    and an item re-created from one of them is credited to whoever re-creates
    it, as before. The foreign key is named so that the downgrade can drop it
    on PostgreSQL.
    """
    with op.batch_alter_table("deleted_objects", schema=None) as batch_op:
        batch_op.add_column(sa.Column("created_by_user_id", sa.Integer(), nullable=True))
        batch_op.create_index(
            "ix_deleted_objects_created_by_user_id",
            ["created_by_user_id"],
            unique=False,
            postgresql_where=sa.text("created_by_user_id IS NOT NULL"),
            sqlite_where=sa.text("created_by_user_id IS NOT NULL"),
        )
        batch_op.create_foreign_key(
            "fk_deleted_objects_created_by_user_id",
            "users",
            ["created_by_user_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("deleted_objects", schema=None) as batch_op:
        batch_op.drop_constraint("fk_deleted_objects_created_by_user_id", type_="foreignkey")
        batch_op.drop_index(
            "ix_deleted_objects_created_by_user_id",
            postgresql_where=sa.text("created_by_user_id IS NOT NULL"),
            sqlite_where=sa.text("created_by_user_id IS NOT NULL"),
        )
        batch_op.drop_column("created_by_user_id")
