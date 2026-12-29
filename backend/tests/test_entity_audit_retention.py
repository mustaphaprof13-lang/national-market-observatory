import uuid

from app.db.session import SessionLocal
from app.models.catalog import Category, Product
from app.models.organization import Organization
from app.models.organization_audit import OrganizationAuditLog
from app.models.product_audit import ProductAuditLog


def test_organization_audit_survives_organization_deletion():
    db = SessionLocal()
    organization = Organization(
        legal_name=f"Audit retention {uuid.uuid4().hex[:10]}",
        organization_type="manufacturer",
        country_code="DZ",
        status="approved",
    )
    db.add(organization)
    db.flush()
    record = OrganizationAuditLog(
        organization_id=organization.id,
        actor="admin",
        action="organization_review",
        previous_status="pending",
        new_status="approved",
    )
    db.add(record)
    db.commit()
    organization_id, record_id = organization.id, record.id

    try:
        db.query(Organization).filter(Organization.id == organization_id).delete()
        db.commit()
        assert db.get(OrganizationAuditLog, record_id) is not None
    finally:
        db.query(OrganizationAuditLog).filter(OrganizationAuditLog.id == record_id).delete()
        db.query(Organization).filter(Organization.id == organization_id).delete()
        db.commit()
        db.close()


def test_product_audit_survives_product_deletion():
    db = SessionLocal()
    category = Category(
        code=f"audit-{uuid.uuid4().hex[:10]}",
        name_ar="اختبار حفظ سجل التدقيق",
    )
    db.add(category)
    db.flush()
    product = Product(
        category_id=category.id,
        product_name=f"Audit retention {uuid.uuid4().hex[:10]}",
        status="published",
    )
    db.add(product)
    db.flush()
    record = ProductAuditLog(
        product_id=product.id,
        actor="admin",
        action="product_review",
        previous_status="pending",
        new_status="published",
    )
    db.add(record)
    db.commit()
    product_id, category_id, record_id = product.id, category.id, record.id

    try:
        db.query(Product).filter(Product.id == product_id).delete()
        db.commit()
        assert db.get(ProductAuditLog, record_id) is not None
    finally:
        db.query(ProductAuditLog).filter(ProductAuditLog.id == record_id).delete()
        db.query(Product).filter(Product.id == product_id).delete()
        db.query(Category).filter(Category.id == category_id).delete()
        db.commit()
        db.close()
