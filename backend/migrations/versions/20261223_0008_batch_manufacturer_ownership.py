"""Keep batch manufacturer ownership aligned with its product.

Revision ID: 20261223_0008
Revises: 20261222_0007
"""
from alembic import op
import sqlalchemy as sa

revision = "20261223_0008"
down_revision = "20261222_0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(sa.text("""
        UPDATE batches AS batch
        SET manufacturer_id = product.organization_id
        FROM product_variants AS variant
        JOIN products AS product ON product.id = variant.product_id
        WHERE variant.id = batch.variant_id
          AND batch.manufacturer_id IS DISTINCT FROM product.organization_id
    """))
    op.execute(sa.text("""
        CREATE FUNCTION sync_batch_manufacturer_id() RETURNS trigger AS $$
        BEGIN
            SELECT product.organization_id INTO NEW.manufacturer_id
            FROM product_variants AS variant
            JOIN products AS product ON product.id = variant.product_id
            WHERE variant.id = NEW.variant_id;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
    """))
    op.execute(sa.text("""
        CREATE TRIGGER trg_batch_sync_manufacturer
        BEFORE INSERT OR UPDATE OF variant_id, manufacturer_id ON batches
        FOR EACH ROW EXECUTE FUNCTION sync_batch_manufacturer_id()
    """))
    op.execute(sa.text("""
        CREATE FUNCTION sync_product_batches_manufacturer_id() RETURNS trigger AS $$
        BEGIN
            IF NEW.organization_id IS DISTINCT FROM OLD.organization_id THEN
                UPDATE batches AS batch
                SET manufacturer_id = NEW.organization_id
                FROM product_variants AS variant
                WHERE variant.id = batch.variant_id
                  AND variant.product_id = NEW.id;
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
    """))
    op.execute(sa.text("""
        CREATE TRIGGER trg_product_sync_batch_manufacturer
        AFTER UPDATE OF organization_id ON products
        FOR EACH ROW EXECUTE FUNCTION sync_product_batches_manufacturer_id()
    """))


def downgrade() -> None:
    op.execute(sa.text("DROP TRIGGER IF EXISTS trg_product_sync_batch_manufacturer ON products"))
    op.execute(sa.text("DROP FUNCTION IF EXISTS sync_product_batches_manufacturer_id()"))
    op.execute(sa.text("DROP TRIGGER IF EXISTS trg_batch_sync_manufacturer ON batches"))
    op.execute(sa.text("DROP FUNCTION IF EXISTS sync_batch_manufacturer_id()"))
