"""Remove cascading account FK from review audit history.

Revision ID: 20261228_0013
Revises: 20261228_0012
"""
from alembic import op

revision = "20261228_0013"
down_revision = "20261228_0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint(
        "account_audit_logs_account_id_fkey",
        "account_audit_logs",
        type_="foreignkey",
    )


def downgrade() -> None:
    op.create_foreign_key(
        "account_audit_logs_account_id_fkey",
        "account_audit_logs",
        "organization_users",
        ["account_id"],
        ["id"],
        ondelete="CASCADE",
    )
