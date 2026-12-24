"""Constrain laboratory accreditation dates and statuses at database level.

Revision ID: 20261224_0011
Revises: 20261223_0010
"""
from alembic import op
import sqlalchemy as sa

revision = "20261224_0011"
down_revision = "20261223_0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_check_constraint(
        "ck_laboratory_accreditations_date_order",
        "laboratory_accreditations",
        "expiry_date >= issue_date",
    )
    op.create_check_constraint(
        "ck_laboratory_accreditations_status",
        "laboratory_accreditations",
        "status IN ('pending', 'verified', 'rejected')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_laboratory_accreditations_status",
        "laboratory_accreditations",
        type_="check",
    )
    op.drop_constraint(
        "ck_laboratory_accreditations_date_order",
        "laboratory_accreditations",
        type_="check",
    )
