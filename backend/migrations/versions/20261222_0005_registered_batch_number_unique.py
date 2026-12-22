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

    # The initial schema migration uses Base.metadata.create_all(), which
    # already creates metadata indexes on a fresh database. Existing databases
    # with pre-existing tables may not have received this index, so inspect
    # PostgreSQL before creating it.
    inspector = sa.inspect(connection)
    existing_indexes = {item["name"] for item in inspector.get_indexes("batches")}
    if INDEX_NAME not in existing_indexes:
        op.create_index(
            INDEX_NAME,
            "batches",
            [sa.text("lower(btrim(batch_number))")],
            unique=True,
            postgresql_where=sa.text("status = 'registered'"),
        )


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    existing_indexes = {item["name"] for item in inspector.get_indexes("batches")}
    if INDEX_NAME in existing_indexes:
        op.drop_index(INDEX_NAME, table_name="batches")
