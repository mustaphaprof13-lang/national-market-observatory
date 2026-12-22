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


def _normalize_pg_expression(value: str | None) -> str:
    """Normalize pg_get_expr output for a strict structural comparison."""
    if value is None:
        return ""
    return (
        value.lower()
        .replace('"', "")
        .replace("'", "")
        .replace("::text", "")
        .replace("(", "")
        .replace(")", "")
        .replace(" ", "")
        .replace("\n", "")
        .replace("\t", "")
    )


def _existing_index(connection):
    return connection.execute(
        sa.text(
            """
            SELECT table_class.relname AS table_name,
                   index_data.indisunique AS is_unique,
                   pg_get_expr(index_data.indexprs, index_data.indrelid) AS expressions,
                   pg_get_expr(index_data.indpred, index_data.indrelid) AS predicate
            FROM pg_class AS index_class
            JOIN pg_namespace AS index_namespace
              ON index_namespace.oid = index_class.relnamespace
            JOIN pg_index AS index_data
              ON index_data.indexrelid = index_class.oid
            JOIN pg_class AS table_class
              ON table_class.oid = index_data.indrelid
            WHERE index_namespace.nspname = current_schema()
              AND index_class.relname = :index_name
            """
        ),
        {"index_name": INDEX_NAME},
    ).mappings().first()


def _validate_existing_index(index) -> None:
    if index is None:
        return
    expression = _normalize_pg_expression(index["expressions"])
    predicate = _normalize_pg_expression(index["predicate"])
    if (
        index["table_name"] != "batches"
        or not index["is_unique"]
        or expression != "lowerbtrimbatch_number"
        or predicate != "status=registered"
    ):
        raise RuntimeError(
            f"Existing index {INDEX_NAME!r} has an unexpected definition; "
            "refusing to treat it as the registered-batch uniqueness constraint"
        )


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

    # The initial schema migration uses current metadata and may already have
    # created this index. Validate that it is the exact intended constraint;
    # never let a same-named but weaker index be accepted silently.
    existing = _existing_index(connection)
    _validate_existing_index(existing)
    if existing is None:
        op.execute(sa.text(f"""
            CREATE UNIQUE INDEX {INDEX_NAME}
            ON batches (lower(btrim(batch_number)))
            WHERE status = 'registered'
        """))


def downgrade() -> None:
    op.execute(sa.text(
        f"DROP INDEX IF EXISTS {INDEX_NAME}"
    ))
