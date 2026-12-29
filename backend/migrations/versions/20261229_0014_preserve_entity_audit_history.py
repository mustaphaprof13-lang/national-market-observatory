"""Remove cascading FKs from organization and product audit history.

Revision ID: 20261229_0014
Revises: 20261228_0013
"""
from alembic import op

revision = "20261229_0014"
down_revision = "20261228_0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint(
        "organization_audit_logs_organization_id_fkey",
        "organization_audit_logs",
        type_="foreignkey",
    )
    op.drop_constraint(
        "product_audit_logs_product_id_fkey",
        "product_audit_logs",
        type_="foreignkey",
    )


def downgrade() -> None:
    op.create_foreign_key(
        "organization_audit_logs_organization_id_fkey",
        "organization_audit_logs",
        "organizations",
        ["organization_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "product_audit_logs_product_id_fkey",
        "product_audit_logs",
        "products",
        ["product_id"],
        ["id"],
        ondelete="CASCADE",
    )
