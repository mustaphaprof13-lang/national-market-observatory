"""Enforce unique normalized numbers for registered batches.

Revision ID: 20261222_0004
Revises: 20261222_0003
"""
from alembic import op
import sqlalchemy as sa

revision = "20261222_0004"
down_revision = "20261222_0003"
branch_labels = None
depends_on = None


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
    op.create_index(
        "uq_batches_registered_normalized_batch_number",
        "batches",
        [sa.text("lower(btrim(batch_number))")],
        unique=True,
        postgresql_where=sa.text("status = 'registered'"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_batches_registered_normalized_batch_number",
        table_name="batches",
    )
