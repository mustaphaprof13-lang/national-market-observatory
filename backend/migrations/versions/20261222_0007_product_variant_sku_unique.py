"""Enforce normalized SKU uniqueness per organization at database level.

Revision ID: 20261222_0007
Revises: 20261222_0006
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "20261222_0007"
down_revision = "20261222_0006"
branch_labels = None
depends_on = None

INDEX_NAME = "uq_product_variants_org_normalized_sku"


def upgrade() -> None:
    inspector = inspect(op.get_bind())
    columns = {column["name"] for column in inspector.get_columns("product_variants")}
    if "organization_id" not in columns:
        op.add_column(
            "product_variants",
            sa.Column("organization_id", sa.UUID(), nullable=True),
        )

    foreign_keys = inspector.get_foreign_keys("product_variants")
    has_organization_fk = any(
        constraint.get("referred_table") == "organizations"
        and constraint.get("constrained_columns") == ["organization_id"]
        and constraint.get("referred_columns") == ["id"]
        for constraint in foreign_keys
    )
    if not has_organization_fk:
        op.create_foreign_key(
            "fk_product_variants_organization_id",
            "product_variants",
            "organizations",
            ["organization_id"],
            ["id"],
        )
    op.execute(sa.text("""
        UPDATE product_variants AS variant
        SET organization_id = product.organization_id
        FROM products AS product
        WHERE product.id = variant.product_id
    """))

    duplicate = op.get_bind().execute(sa.text("""
        SELECT organization_id, lower(btrim(sku)) AS normalized_sku
        FROM product_variants
        WHERE organization_id IS NOT NULL
          AND sku IS NOT NULL
          AND btrim(sku) <> ''
        GROUP BY organization_id, lower(btrim(sku))
        HAVING count(*) > 1
        LIMIT 1
    """)).first()
    if duplicate is not None:
        raise RuntimeError(
            "Cannot enforce per-organization normalized SKU uniqueness: "
            f"duplicate normalized SKU {duplicate.normalized_sku!r} "
            f"exists in organization {duplicate.organization_id}"
        )

    op.execute(sa.text(f"""
        CREATE UNIQUE INDEX {INDEX_NAME}
        ON product_variants (organization_id, lower(btrim(sku)))
        WHERE organization_id IS NOT NULL
          AND sku IS NOT NULL
          AND btrim(sku) <> ''
    """))
    op.execute(sa.text("""
        CREATE FUNCTION sync_variant_organization_id() RETURNS trigger AS $$
        BEGIN
            SELECT organization_id INTO NEW.organization_id
            FROM products WHERE id = NEW.product_id;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
    """))
    op.execute(sa.text("""
        CREATE TRIGGER trg_product_variant_sync_organization
        BEFORE INSERT OR UPDATE OF product_id, organization_id ON product_variants
        FOR EACH ROW EXECUTE FUNCTION sync_variant_organization_id()
    """))
    op.execute(sa.text("""
        CREATE FUNCTION sync_product_variants_organization_id() RETURNS trigger AS $$
        BEGIN
            IF NEW.organization_id IS DISTINCT FROM OLD.organization_id THEN
                UPDATE product_variants
                SET organization_id = NEW.organization_id
                WHERE product_id = NEW.id;
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
    """))
    op.execute(sa.text("""
        CREATE TRIGGER trg_product_sync_variant_organization
        AFTER UPDATE OF organization_id ON products
        FOR EACH ROW EXECUTE FUNCTION sync_product_variants_organization_id()
    """))


def downgrade() -> None:
    op.execute(sa.text("DROP TRIGGER IF EXISTS trg_product_sync_variant_organization ON products"))
    op.execute(sa.text("DROP FUNCTION IF EXISTS sync_product_variants_organization_id()"))
    op.execute(sa.text("DROP TRIGGER IF EXISTS trg_product_variant_sync_organization ON product_variants"))
    op.execute(sa.text("DROP FUNCTION IF EXISTS sync_variant_organization_id()"))
    op.drop_index(INDEX_NAME, table_name="product_variants")
    inspector = inspect(op.get_bind())
    for foreign_key in inspector.get_foreign_keys("product_variants"):
        if (
            foreign_key.get("referred_table") == "organizations"
            and foreign_key.get("constrained_columns") == ["organization_id"]
            and foreign_key.get("referred_columns") == ["id"]
            and foreign_key.get("name")
        ):
            op.drop_constraint(
                foreign_key["name"], "product_variants", type_="foreignkey"
            )
            break
    columns = {column["name"] for column in inspector.get_columns("product_variants")}
    if "organization_id" in columns:
        op.drop_column("product_variants", "organization_id")
