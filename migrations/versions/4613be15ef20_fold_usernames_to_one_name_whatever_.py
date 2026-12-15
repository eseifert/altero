"""Fold usernames to one name whatever their case.

Sign-in and profile links ignore case, so ``alice`` registered after
``Alice`` could never be reached by name. A unique folded copy now refuses
the second. It is folded here in Python, as every lookup folds, because
SQLite's ``lower()`` folds ASCII only and PostgreSQL's follows the locale.

Names an older version already let collide are kept rather than refused or
renamed: refusing would stop the instance until somebody edits the database,
and a username is what an owner signs in with. The oldest account holds the
folded name; each later one keeps its exact spelling, which still signs in,
and is named in a warning so the administrator can sort them out.

Revision ID: 4613be15ef20
Revises: 0fc6e8f72c98
"""

import logging

import sqlalchemy as sa
from alembic import op

revision = "4613be15ef20"
down_revision = "0fc6e8f72c98"
branch_labels = None
depends_on = None

logger = logging.getLogger("alembic.runtime.migration")


def upgrade() -> None:
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.add_column(sa.Column("username_key", sa.String(length=255), nullable=True))

    connection = op.get_bind()
    users = sa.table(
        "users", sa.column("id", sa.Integer), sa.column("username"), sa.column("username_key")
    )
    held: dict[str, str] = {}
    for user_id, username in connection.execute(
        sa.select(users.c.id, users.c.username).order_by(users.c.id)
    ).all():
        key = username.lower()
        if key in held:
            logger.warning(
                "Username %r differs only in case from the older %r; it signs in by its "
                "exact spelling only",
                username,
                held[key],
            )
            continue
        held[key] = username
        connection.execute(sa.update(users).where(users.c.id == user_id).values(username_key=key))

    with op.batch_alter_table("users", schema=None) as batch_op:
        # Named explicitly, as uq_users_email is: SQLite's batch mode rebuilds
        # the table from the constraint list, where an anonymous one fails.
        batch_op.create_unique_constraint("uq_users_username_key", ["username_key"])


def downgrade() -> None:
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.drop_constraint("uq_users_username_key", type_="unique")
        batch_op.drop_column("username_key")
