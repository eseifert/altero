"""Invite an account by name.

An invitation named by username or user id is addressed to the account
itself, which may have no address at all, so the invitation's address may
now be null.

Revision ID: 028c328757c6
Revises: cfdf951b0412
"""

import sqlalchemy as sa
from alembic import op

revision = "028c328757c6"
down_revision = "cfdf951b0412"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("invitations", schema=None) as batch_op:
        batch_op.alter_column("email", existing_type=sa.String(length=320), nullable=True)


def downgrade() -> None:
    # An invitation to an account has no address to keep, and cannot be
    # answered by one either.
    op.execute(sa.text("DELETE FROM invitations WHERE email IS NULL"))
    with op.batch_alter_table("invitations", schema=None) as batch_op:
        batch_op.alter_column("email", existing_type=sa.String(length=320), nullable=False)
