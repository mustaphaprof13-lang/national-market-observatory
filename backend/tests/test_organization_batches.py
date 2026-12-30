import uuid

from fastapi.testclient import TestClient
from pwdlib import PasswordHash

from app.core.config import settings
from app.db.session import SessionLocal
from app.main import app
from app.models.batch_audit import BatchAuditLog
from app.models.catalog import Batch, Category, EvidenceRecord, Product, ProductVariant
from app.models.organization import Organization
from app.models.organization_user import OrganizationUser
from app.api.routes.auth import create_access_token


def test_organization_batch_and_evidence_endpoints_enforce_tenant_isolation(monkeypatch):
    monkeypatch.setattr(settings, "secret_key", "test-secret-key-with-enough-entropy-for-batch-tests")
    monkeypatch.setattr(settings, "admin_api_key", "batch-isolation-admin-test-key")
    db = SessionLocal()
    suffix = uuid.uuid4().hex[:10]
    category = Category(code=f"batch-tenant-{suffix}", name_ar="تصنيف دفعات")
    org_a = Organization(legal_name=f"مصنع ألف {suffix}", organization_type="manufacturer", country_code="DZ", status="approved")
    org_b = Organization(legal_name=f"مصنع باء {suffix}", organization_type="manufacturer", country_code="DZ", status="approved")
    db.add_all([category, org_a, org_b]); db.flush()
    product_a = Product(organization_id=org_a.id, category_id=category.id, product_name="منتج ألف", status="published")
    product_b = Product(organization_id=org_b.id, category_id=category.id, product_name="منتج باء", status="published")
    db.add_all([product_a, product_b]); db.flush()
    variant_a = ProductVariant(product_id=product_a.id, variant_name="عبوة ألف")
    variant_b = ProductVariant(product_id=product_b.id, variant_name="عبوة باء")
    db.add_all([variant_a, variant_b]); db.flush()
    hasher = PasswordHash.recommended()
    user_a = OrganizationUser(organization_id=org_a.id, email=f"batch-a-{suffix}@example.dz", password_hash=hasher.hash("Test-Password-42!"), role="organization_admin", status="approved")
    user_b = OrganizationUser(organization_id=org_b.id, email=f"batch-b-{suffix}@example.dz", password_hash=hasher.hash("Test-Password-42!"), role="organization_admin", status="approved")
    db.add_all([user_a, user_b]); db.commit()
    ids = {"category": category.id, "orgs": [org_a.id, org_b.id], "products": [product_a.id, product_b.id],
           "variants": [variant_a.id, variant_b.id], "users": [user_a.id, user_b.id]}
    token_a, token_b = create_access_token(user_a), create_access_token(user_b)
    db.close()
    batch_id = evidence_id = None
    try:
        with TestClient(app) as client:
            ha, hb = {"Authorization": f"Bearer {token_a}"}, {"Authorization": f"Bearer {token_b}"}
            created = client.post("/api/v1/batches/me", headers=ha, json={"variant_id": str(ids["variants"][0]), "batch_number": f"ORG-{suffix}"})
            assert created.status_code == 201
            batch_id = uuid.UUID(created.json()["data"]["id"])
            assert created.json()["data"]["status"] == "pending"
            foreign_variant = client.post("/api/v1/batches/me", headers=ha, json={"variant_id": str(ids["variants"][1]), "batch_number": f"FORGED-{suffix}"})
            assert foreign_variant.status_code == 404
            list_a = client.get("/api/v1/batches/me", headers=ha).json()["data"]
            list_b = client.get("/api/v1/batches/me", headers=hb).json()["data"]
            assert str(batch_id) in {row["id"] for row in list_a}
            assert str(batch_id) not in {row["id"] for row in list_b}
            evidence = client.post(f"/api/v1/batches/{batch_id}/evidence/me", headers=ha, json={"evidence_type": "certificate"})
            assert evidence.status_code == 201
            evidence_id = uuid.UUID(evidence.json()["data"]["id"])
            assert evidence.json()["data"]["verification_status"] == "pending"
            foreign_evidence = client.post(f"/api/v1/batches/{batch_id}/evidence/me", headers=hb, json={"evidence_type": "certificate"})
            assert foreign_evidence.status_code == 403
            foreign_upload = client.post(
                f"/api/v1/batches/{batch_id}/evidence/me/upload",
                headers=hb,
                data={"evidence_type": "certificate"},
                files={"file": ("proof.pdf", b"%PDF-1.4 tenant isolation test", "application/pdf")},
            )
            assert foreign_upload.status_code == 403
            assert client.post("/api/v1/batches/me", json={"variant_id": str(ids["variants"][0]), "batch_number": "NOAUTH"}).status_code == 401
            assert client.get("/api/v1/admin/reviews/evidence/pending").status_code == 401
            assert client.get("/api/v1/admin/reviews/evidence/pending", headers={"X-Admin-Key": "wrong-key"}).status_code == 401
    finally:
        cleanup = SessionLocal()
        if evidence_id:
            cleanup.query(EvidenceRecord).filter(EvidenceRecord.id == evidence_id).delete(synchronize_session=False)
        if batch_id:
            cleanup.query(BatchAuditLog).filter(BatchAuditLog.batch_id == batch_id).delete(synchronize_session=False)
            cleanup.query(Batch).filter(Batch.id == batch_id).delete(synchronize_session=False)
        cleanup.query(OrganizationUser).filter(OrganizationUser.id.in_(ids["users"])).delete(synchronize_session=False)
        cleanup.query(ProductVariant).filter(ProductVariant.id.in_(ids["variants"])).delete(synchronize_session=False)
        cleanup.query(Product).filter(Product.id.in_(ids["products"])).delete(synchronize_session=False)
        cleanup.query(Organization).filter(Organization.id.in_(ids["orgs"])).delete(synchronize_session=False)
        cleanup.query(Category).filter(Category.id == ids["category"]).delete(synchronize_session=False)
        cleanup.commit(); cleanup.close()


def test_batch_manufacturer_is_synced_to_product_owner():
    db = SessionLocal()
    suffix = uuid.uuid4().hex[:10]
    category = Category(code=f"batch-owner-{suffix}", name_ar="اختبار ملكية الدفعة")
    org_a = Organization(legal_name=f"مالك أ {suffix}", organization_type="manufacturer", country_code="DZ", status="approved")
    org_b = Organization(legal_name=f"مالك ب {suffix}", organization_type="manufacturer", country_code="DZ", status="approved")
    db.add_all([category, org_a, org_b])
    db.flush()
    product = Product(organization_id=org_a.id, category_id=category.id, product_name="منتج اختبار", status="published")
    db.add(product)
    db.flush()
    variant = ProductVariant(product_id=product.id, organization_id=org_a.id, variant_name="نسخة")
    db.add(variant)
    db.flush()
    batch = Batch(variant_id=variant.id, manufacturer_id=org_b.id, batch_number=f"OWN-{suffix}", status="pending")
    db.add(batch)
    db.commit()
    ids = (category.id, org_a.id, org_b.id, product.id, variant.id, batch.id)
    try:
        assert db.get(Batch, ids[5]).manufacturer_id == ids[1]
        db.query(Product).filter(Product.id == ids[3]).update(
            {Product.organization_id: ids[2]}, synchronize_session=False
        )
        db.commit()
        db.expire_all()
        assert db.get(Batch, ids[5]).manufacturer_id == ids[2]
    finally:
        cleanup = SessionLocal()
        cleanup.query(Batch).filter(Batch.id == ids[5]).delete(synchronize_session=False)
        cleanup.query(ProductVariant).filter(ProductVariant.id == ids[4]).delete(synchronize_session=False)
        cleanup.query(Product).filter(Product.id == ids[3]).delete(synchronize_session=False)
        cleanup.query(Organization).filter(Organization.id.in_([ids[1], ids[2]])).delete(synchronize_session=False)
        cleanup.query(Category).filter(Category.id == ids[0]).delete(synchronize_session=False)
        cleanup.commit()
        cleanup.close()
