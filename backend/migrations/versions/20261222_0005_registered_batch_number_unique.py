"""Enforce unique normalized numbers for registered batches.

Revision ID: 20261222_0005
Revises: 20261222_0004
"""
from alembic import op
import sqlalchemy as sa

revision = "20261222_0005"
down_revision = "20261222_0004"
branch_labels = None
depends_on = None

INDEX_NAME = "uq_batches_registered_normalized_batch_number"


def upgrade() -> None:
    connection = op.get_bind()
    duplicate = connection.execute(sa.text("""
        SELECT lower(btrim(batch_number)) AS normalized_number
        FROM batches
        WHERE status = 'registered'
        GROUP BY lower(btrim(batch_number))
        HAVING count(*) > 1
        LIMIT 1
    """)).first()
    if duplicate is not None:
        raise RuntimeError(
            "Cannot enforce unique registered batch numbers: "
            f"duplicate normalized number {duplicate[0]!r} already exists"
        )

    # The initial migration may have created this metadata index already.
    # IF NOT EXISTS makes the migration safe for both fresh and upgraded schemas.
    op.execute(sa.text("""
        CREATE UNIQUE INDEX IF NOT EXISTS uq_batches_registered_normalized_batch_number
        ON batches (lower(btrim(batch_number)))
        WHERE status = 'registered'
    """))


def downgrade() -> None:
    op.execute(sa.text(
        "DROP INDEX IF EXISTS uq_batches_registered_normalized_batch_number"
    ))
