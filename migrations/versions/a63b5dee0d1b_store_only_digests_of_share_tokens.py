"""Store only digests of collection share tokens.

A share's token was stored as it is, so a copy of the database was a set of
working links. Each is replaced by its SHA-256, which is what is looked up
now; the links already sent out keep working.

There is no way back: a digest cannot be turned into its token again, so a
downgrade leaves the digests, and every existing link stops resolving.

Revision ID: a63b5dee0d1b
Revises: 4613be15ef20
"""

import hashlib

import sqlalchemy as sa
from alembic import op

revision = "a63b5dee0d1b"
down_revision = "4613be15ef20"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    shares = sa.table("collection_shares", sa.column("id", sa.Integer), sa.column("token"))
    for share_id, token in connection.execute(sa.select(shares.c.id, shares.c.token)).all():
        connection.execute(
            shares.update()
            .where(shares.c.id == share_id)
            .values(token=hashlib.sha256(token.encode()).hexdigest())
        )


def downgrade() -> None:
    pass
