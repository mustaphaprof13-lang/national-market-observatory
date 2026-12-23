"""Reject blank batch numbers and non-positive variant quantities.

Revision ID: 20261223_0010
Revises: 20261223_0009
"""
from alembic import op
import sqlalchemy as sa

revision = "20261223_0010"
down_revision = "20261223_0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(sa.text("""
        CREATE FUNCTION enforce_batch_number_nonblank() RETURNS trigger AS $$
        BEGIN
            IF NEW.batch_number IS NULL OR btrim(NEW.batch_number) = '' THEN
                RAISE EXCEPTION 'batch_number must not be blank'
                    USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
    """))
    op.execute(sa.text("""
        CREATE TRIGGER trg_batch_number_nonblank
        BEFORE INSERT OR UPDATE OF batch_number ON batches
        FOR EACH ROW EXECUTE FUNCTION enforce_batch_number_nonblank()
    """))
    op.execute(sa.text("""
        CREATE FUNCTION enforce_variant_quantity_positive() RETURNS trigger AS $$
        BEGIN
            IF NEW.net_quantity IS NOT NULL AND NEW.net_quantity <= 0 THEN
                RAISE EXCEPTION 'net_quantity must be positive when provided'
                    USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
    """))
    op.execute(sa.text("""
        CREATE TRIGGER trg_variant_quantity_positive
        BEFORE INSERT OR UPDATE OF net_quantity ON product_variants
        FOR EACH ROW EXECUTE FUNCTION enforce_variant_quantity_positive()
    """))


def downgrade() -> None:
    op.execute(sa.text("DROP TRIGGER IF EXISTS trg_variant_quantity_positive ON product_variants"))
    op.execute(sa.text("DROP FUNCTION IF EXISTS enforce_variant_quantity_positive()"))
    op.execute(sa.text("DROP TRIGGER IF EXISTS trg_batch_number_nonblank ON batches"))
    op.execute(sa.text("DROP FUNCTION IF EXISTS enforce_batch_number_nonblank()"))
