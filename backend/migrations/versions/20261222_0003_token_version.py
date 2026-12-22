"""Add per-user bearer token version for immediate revocation.

Revision ID: 20261222_0003
Revises: 20261221_0002
"""
from alembic import op
import sqlalchemy as sa

revision = "20261222_0003"
down_revision = "20261221_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    columns = {column["name"] for column in inspector.get_columns("organization_users")}
    if "token_version" not in columns:
        op.add_column(
            "organization_users",
            sa.Column("token_version", sa.Integer(), nullable=False, server_default="0"),
        )


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    columns = {column["name"] for column in inspector.get_columns("organization_users")}
    if "token_version" in columns:
        op.drop_column("organization_users", "token_version")
