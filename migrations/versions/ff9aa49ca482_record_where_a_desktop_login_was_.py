"""Record where a desktop login was started from.

The page that approves a login says when and from which address it was
started, and what the client called itself. Kept only as long as the
session, which expires after half an hour.

Revision ID: ff9aa49ca482
Revises: a63b5dee0d1b
"""

import sqlalchemy as sa
from alembic import op

revision = "ff9aa49ca482"
down_revision = "a63b5dee0d1b"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("login_sessions", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("address", sa.String(length=45), server_default="", nullable=False)
        )
        batch_op.add_column(
            sa.Column("user_agent", sa.String(length=255), server_default="", nullable=False)
        )


def downgrade() -> None:
    with op.batch_alter_table("login_sessions", schema=None) as batch_op:
        batch_op.drop_column("user_agent")
        batch_op.drop_column("address")
