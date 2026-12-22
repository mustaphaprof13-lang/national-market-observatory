"""Add email verification state and single-use account action tokens.

Revision ID: 20261221_0002
Revises: 20261221_0001
"""
from alembic import op
import sqlalchemy as sa

revision = "20261221_0002"
down_revision = "20261221_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    columns = {column["name"] for column in inspector.get_columns("organization_users")}
    if "email_verified" not in columns:
        op.add_column(
            "organization_users",
            sa.Column("email_verified", sa.Boolean(), nullable=False, server_default=sa.false()),
        )

    if not inspector.has_table("auth_action_tokens"):
        op.create_table(
            "auth_action_tokens",
            sa.Column("id", sa.UUID(), nullable=False),
            sa.Column("user_id", sa.UUID(), sa.ForeignKey("organization_users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("purpose", sa.String(length=30), nullable=False),
            sa.Column("token_hash", sa.String(length=64), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("token_hash"),
        )
        op.create_index("ix_auth_action_tokens_user_id", "auth_action_tokens", ["user_id"])
        op.create_index("ix_auth_action_tokens_purpose", "auth_action_tokens", ["purpose"])
        op.create_index("ix_auth_action_tokens_token_hash", "auth_action_tokens", ["token_hash"])


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if inspector.has_table("auth_action_tokens"):
        for index_name in (
            "ix_auth_action_tokens_token_hash",
            "ix_auth_action_tokens_purpose",
            "ix_auth_action_tokens_user_id",
        ):
            op.drop_index(index_name, table_name="auth_action_tokens")
        op.drop_table("auth_action_tokens")
    columns = {column["name"] for column in inspector.get_columns("organization_users")}
    if "email_verified" in columns:
        op.drop_column("organization_users", "email_verified")
