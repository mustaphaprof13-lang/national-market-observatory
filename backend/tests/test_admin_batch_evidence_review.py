from uuid import uuid4

from fastapi.testclient import TestClient
from app.core.config import settings
from app.db.session import SessionLocal
from app.main import app
from app.models.batch_audit import BatchAuditLog
from app.models.catalog import Batch, Category, EvidenceRecord, Product, ProductVariant
from app.models.organization import Organization


def test_admin_batch_and_evidence_review_audit_and_visibility(monkeypatch):
    monkeypatch.setattr(settings, "admin_api_key", "review-test-key")
    db = SessionLocal()
    suffix = uuid4().hex[:8]
    category = Category(code=f"review-{suffix}", name_ar="مراجعة")
    org = Organization(legal_name=f"مؤسسة مراجعة {suffix}", organization_type="manufacturer",
                       country_code="DZ", status="approved")
    db.add_all([category, org]); db.flush()
    product = Product(organization_id=org.id, category_id=category.id, product_name=f"منتج {suffix}", status="published")
    db.add(product); db.flush()
    variant = ProductVariant(product_id=product.id, variant_name="عبوة")
    db.add(variant); db.flush()
    batch = Batch(variant_id=variant.id, manufacturer_id=org.id, batch_number=f"REVIEW-{suffix}", status="pending")
    db.add(batch); db.flush()
    evidence = EvidenceRecord(evidence_type="certificate", subject_type="batch", subject_id=batch.id,
                              source_organization_id=org.id, verification_status="pending")
    db.add(evidence); db.commit()
    bid, eid, vid, pid, cid, oid = batch.id, evidence.id, variant.id, product.id, category.id, org.id
    db.close()
    headers = {"X-Admin-Key": "review-test-key"}
    try:
        with TestClient(app) as client:
            assert client.get("/api/v1/admin/reviews/batches/pending", headers=headers).status_code == 200
            protected_file_url = f"/api/v1/admin/reviews/evidence/{uuid4()}/file"
            assert client.get(protected_file_url).status_code == 401
            assert client.get(protected_file_url, headers={"X-Admin-Key": "wrong-key"}).status_code == 401
            assert client.patch(f"/api/v1/admin/reviews/batches/{bid}", json={"status":"registered"}, headers=headers).status_code == 200
            assert client.patch(f"/api/v1/admin/reviews/evidence/{eid}", json={"status":"verified"}, headers=headers).status_code == 200
            audit = client.get("/api/v1/admin/reviews/audit", headers=headers)
            assert audit.status_code == 200
            assert {x["action"] for x in audit.json()["data"]} >= {"admin_batch_review", "admin_evidence_review"}
            assert client.patch(f"/api/v1/admin/reviews/batches/{bid}", json={"status":"registered"}, headers=headers).status_code == 404
            public_record = client.get(f"/api/v1/batches/{bid}/verification")
            assert public_record.status_code == 200
            verified_evidence = public_record.json()["data"]["verified_evidence"]
            assert len(verified_evidence) == 1
            assert verified_evidence[0]["file_attached"] is False
            assert verified_evidence[0]["issuer"] == f"مؤسسة مراجعة {suffix}"
            assert "accreditation_number" not in verified_evidence[0]
    finally:
        db = SessionLocal()
        db.query(BatchAuditLog).filter(BatchAuditLog.batch_id == bid).delete(synchronize_session=False)
        db.query(EvidenceRecord).filter(EvidenceRecord.id == eid).delete(synchronize_session=False)
        db.query(Batch).filter(Batch.id == bid).delete(synchronize_session=False)
        db.query(ProductVariant).filter(ProductVariant.id == vid).delete(synchronize_session=False)
        db.query(Product).filter(Product.id == pid).delete(synchronize_session=False)
        db.query(Organization).filter(Organization.id == oid).delete(synchronize_session=False)
        db.query(Category).filter(Category.id == cid).delete(synchronize_session=False)
        db.commit(); db.close()
