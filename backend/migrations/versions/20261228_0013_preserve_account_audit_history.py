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
    # Audit records intentionally survive account deletion and may contain
    # orphaned account IDs. NOT VALID restores FK enforcement for new writes
    # without requiring old audit rows to reference a live account.
    op.execute(
        """
        ALTER TABLE account_audit_logs
        ADD CONSTRAINT account_audit_logs_account_id_fkey
        FOREIGN KEY (account_id) REFERENCES organization_users (id)
        ON DELETE CASCADE NOT VALID;
        """
    )
