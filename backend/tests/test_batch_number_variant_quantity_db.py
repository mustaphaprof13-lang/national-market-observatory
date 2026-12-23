import uuid

import pytest
from sqlalchemy.exc import DBAPIError

from app.db.session import SessionLocal
from app.models.catalog import Batch, Category, Product, ProductVariant
from app.models.organization import Organization


def test_database_rejects_blank_batch_number_and_nonpositive_variant_quantity():
    db = SessionLocal()
    suffix = uuid.uuid4().hex[:10]
    category = Category(code=f"validity-{suffix}", name_ar="اختبار صلاحية القيم")
    organization = Organization(
        legal_name=f"مؤسسة اختبار القيم {suffix}",
        organization_type="manufacturer",
        country_code="DZ",
        status="approved",
    )
    db.add_all([category, organization])
    db.flush()
    product = Product(
        organization_id=organization.id,
        category_id=category.id,
        product_name=f"منتج اختبار القيم {suffix}",
        status="published",
    )
    db.add(product)
    db.flush()
    variant = ProductVariant(product_id=product.id, variant_name="عبوة", net_quantity=1)
    db.add(variant)
    db.flush()
    category_id, organization_id, product_id, variant_id = (
        category.id, organization.id, product.id, variant.id
    )
    # Persist fixtures so rolling back the first rejected write does not erase them.
    db.commit()
    try:
        db.add(Batch(
            variant_id=variant_id,
            manufacturer_id=organization_id,
            batch_number="   ",
            status="pending",
        ))
        with pytest.raises(DBAPIError):
            db.flush()
        db.rollback()

        variant = db.get(ProductVariant, variant_id)
        assert variant is not None
        variant.net_quantity = 0
        with pytest.raises(DBAPIError):
            db.flush()
        db.rollback()
    finally:
        db.close()
        cleanup = SessionLocal()
        cleanup.query(Batch).filter(Batch.variant_id == variant_id).delete(synchronize_session=False)
        cleanup.query(ProductVariant).filter(ProductVariant.id == variant_id).delete(synchronize_session=False)
        cleanup.query(Product).filter(Product.id == product_id).delete(synchronize_session=False)
        cleanup.query(Organization).filter(Organization.id == organization_id).delete(synchronize_session=False)
        cleanup.query(Category).filter(Category.id == category_id).delete(synchronize_session=False)
        cleanup.commit()
        cleanup.close()
