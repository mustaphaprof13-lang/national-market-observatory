"""Add audit log for admin account review decisions.

Revision ID: 20261228_0012
Revises: 20261224_0011
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20261228_0012"
down_revision = "20261224_0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "account_audit_logs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("account_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organization_users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("actor", sa.String(80), nullable=False, server_default="admin"),
        sa.Column("action", sa.String(40), nullable=False),
        sa.Column("previous_status", sa.String(30), nullable=False),
        sa.Column("new_status", sa.String(30), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_account_audit_logs_account_id", "account_audit_logs", ["account_id"])


def downgrade() -> None:
    op.drop_index("ix_account_audit_logs_account_id", table_name="account_audit_logs")
    op.drop_table("account_audit_logs")
