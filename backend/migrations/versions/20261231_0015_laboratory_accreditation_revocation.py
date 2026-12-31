"""Add auditable laboratory accreditation revocation lifecycle.

Revision ID: 20261231_0015
Revises: 20261229_0014
"""
from alembic import op
import sqlalchemy as sa

revision = "20261231_0015"
down_revision = "20261229_0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "laboratory_accreditations",
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "laboratory_accreditations",
        sa.Column("revocation_reason", sa.Text(), nullable=True),
    )
    op.add_column(
        "accreditation_audit_logs",
        sa.Column("reason", sa.Text(), nullable=True),
    )
    op.drop_constraint(
        "ck_laboratory_accreditations_status",
        "laboratory_accreditations",
        type_="check",
    )
    op.create_check_constraint(
        "ck_laboratory_accreditations_status",
        "laboratory_accreditations",
        "status IN ('pending', 'verified', 'rejected', 'revoked')",
    )
    op.create_check_constraint(
        "ck_laboratory_accreditations_revocation_metadata",
        "laboratory_accreditations",
        "status != 'revoked' OR (revoked_at IS NOT NULL AND length(trim(revocation_reason)) >= 10)",
    )


def downgrade() -> None:
    # A downgrade cannot retain the new status value. Preserve the fact that
    # the accreditation is no longer approved by mapping revoked to rejected.
    op.execute("UPDATE laboratory_accreditations SET status = 'rejected' WHERE status = 'revoked'")
    op.drop_constraint(
        "ck_laboratory_accreditations_revocation_metadata",
        "laboratory_accreditations",
        type_="check",
    )
    op.drop_constraint(
        "ck_laboratory_accreditations_status",
        "laboratory_accreditations",
        type_="check",
    )
    op.create_check_constraint(
        "ck_laboratory_accreditations_status",
        "laboratory_accreditations",
        "status IN ('pending', 'verified', 'rejected')",
    )
    op.drop_column("accreditation_audit_logs", "reason")
    op.drop_column("laboratory_accreditations", "revocation_reason")
    op.drop_column("laboratory_accreditations", "revoked_at")
