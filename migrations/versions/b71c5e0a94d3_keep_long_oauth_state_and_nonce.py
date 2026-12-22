"""Keep a long OAuth state and nonce whole.

Both are returned to the application exactly as it sent them, and some send
more than 255 characters.

Revision ID: b71c5e0a94d3
Revises: 028c328757c6
"""

import sqlalchemy as sa
from alembic import op

revision = "b71c5e0a94d3"
down_revision = "028c328757c6"
branch_labels = None
depends_on = None

COLUMNS = {
    "oauth_authorization_requests": ("state", "nonce"),
    "oauth_codes": ("nonce",),
}


def upgrade() -> None:
    for table, columns in COLUMNS.items():
        with op.batch_alter_table(table, schema=None) as batch_op:
            for column in columns:
                batch_op.alter_column(column, existing_type=sa.String(255), type_=sa.Text())


def downgrade() -> None:
    # A longer value would not fit. Both tables hold sign-ins under way, good
    # for minutes, which can be started again.
    for table, columns in COLUMNS.items():
        for column in columns:
            op.execute(sa.text(f"DELETE FROM {table} WHERE length({column}) > 255"))
        with op.batch_alter_table(table, schema=None) as batch_op:
            for column in columns:
                batch_op.alter_column(column, existing_type=sa.Text(), type_=sa.String(255))
