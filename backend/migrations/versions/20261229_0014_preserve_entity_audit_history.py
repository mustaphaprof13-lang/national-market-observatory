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
    # Initial-schema bootstraps may already reflect the updated models, so
    # these constraints are absent on a clean database. Existing databases
    # created before the model change still need them dropped.
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'organization_audit_logs_organization_id_fkey'
                  AND conrelid = 'organization_audit_logs'::regclass
            ) THEN
                ALTER TABLE organization_audit_logs
                DROP CONSTRAINT organization_audit_logs_organization_id_fkey;
            END IF;
            IF EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'product_audit_logs_product_id_fkey'
                  AND conrelid = 'product_audit_logs'::regclass
            ) THEN
                ALTER TABLE product_audit_logs
                DROP CONSTRAINT product_audit_logs_product_id_fkey;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    # Historical audit rows may intentionally reference deleted entities.
    # NOT VALID restores the old FK behavior for new writes without making
    # rollback fail because of existing orphaned history rows.
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'organization_audit_logs_organization_id_fkey'
                  AND conrelid = 'organization_audit_logs'::regclass
            ) THEN
                ALTER TABLE organization_audit_logs
                ADD CONSTRAINT organization_audit_logs_organization_id_fkey
                FOREIGN KEY (organization_id) REFERENCES organizations (id)
                ON DELETE CASCADE NOT VALID;
            END IF;
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'product_audit_logs_product_id_fkey'
                  AND conrelid = 'product_audit_logs'::regclass
            ) THEN
                ALTER TABLE product_audit_logs
                ADD CONSTRAINT product_audit_logs_product_id_fkey
                FOREIGN KEY (product_id) REFERENCES products (id)
                ON DELETE CASCADE NOT VALID;
            END IF;
        END
        $$;
        """
    )
