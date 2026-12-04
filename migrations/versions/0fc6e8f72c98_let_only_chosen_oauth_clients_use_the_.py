"""Let only chosen OAuth clients use the device authorization grant.

New clients have to be registered with ``--device`` for it. Every client
registered before could use it, and still can: an application relying on it
keeps working through the upgrade.

Revision ID: 0fc6e8f72c98
Revises: 7e2c3d84b07f
"""

import sqlalchemy as sa
from alembic import op

revision = "0fc6e8f72c98"
down_revision = "7e2c3d84b07f"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("oauth_clients", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("device_grant", sa.Boolean(), server_default=sa.false(), nullable=False)
        )
    op.execute(sa.text("UPDATE oauth_clients SET device_grant = true"))


def downgrade() -> None:
    with op.batch_alter_table("oauth_clients", schema=None) as batch_op:
        batch_op.drop_column("device_grant")
