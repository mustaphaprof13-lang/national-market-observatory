"""Enforce unique normalized legal organization names.

Revision ID: 20261222_0006
Revises: 20261222_0005
"""
from alembic import op
import sqlalchemy as sa

revision = "20261222_0006"
down_revision = "20261222_0005"
branch_labels = None
depends_on = None

INDEX_NAME = "uq_organizations_normalized_legal_name"


def _normalize_pg_expression(value: str | None) -> str:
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
        .replace("\\n", "")
        .replace("\\t", "")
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
    if (
        index["table_name"] != "organizations"
        or not index["is_unique"]
        or _normalize_pg_expression(index["expressions"]) != "lowerbtrimlegal_name"
        or _normalize_pg_expression(index["predicate"]) != ""
    ):
        raise RuntimeError(
            f"Existing index {INDEX_NAME!r} has an unexpected definition; "
            "refusing to accept a weaker organization-name uniqueness constraint"
        )


def upgrade() -> None:
    connection = op.get_bind()
    duplicate = connection.execute(sa.text("""
        SELECT lower(btrim(legal_name)) AS normalized_name
        FROM organizations
        GROUP BY lower(btrim(legal_name))
        HAVING count(*) > 1
        LIMIT 1
    """)).first()
    if duplicate is not None:
        raise RuntimeError(
            "Cannot enforce unique normalized organization legal names: "
            f"duplicate name {duplicate[0]!r} already exists"
        )

    existing = _existing_index(connection)
    _validate_existing_index(existing)
    if existing is None:
        op.execute(sa.text(f"""
            CREATE UNIQUE INDEX {INDEX_NAME}
            ON organizations (lower(btrim(legal_name)))
        """))


def downgrade() -> None:
    op.execute(sa.text(f"DROP INDEX IF EXISTS {INDEX_NAME}"))
