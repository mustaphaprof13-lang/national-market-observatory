import uuid

from fastapi.testclient import TestClient
from pwdlib import PasswordHash

from app.api.routes.auth import create_access_token
from app.core.config import settings
from app.db.session import SessionLocal
from app.main import app
from app.models.batch_audit import BatchAuditLog
from app.models.catalog import Batch, Category, EvidenceRecord, Product, ProductVariant
from app.models.organization import Organization
from app.models.organization_user import OrganizationUser


def test_private_evidence_upload_and_admin_only_download(monkeypatch):
    monkeypatch.setattr(settings, "secret_key", "private-evidence-test-secret-key-long-enough")
    monkeypatch.setattr(settings, "admin_api_key", "private-evidence-admin-test-key")
    stored = {}
    monkeypatch.setattr("app.api.routes.batches.evidence_scanner.scan_evidence_file", lambda body: True)
    monkeypatch.setattr(
        "app.api.routes.batches.evidence_storage.put_private_object",
        lambda key, body, content_type: stored.update({key: (body, content_type)}),
    )
    monkeypatch.setattr(
        "app.api.routes.admin_reviews.evidence_storage.get_private_object",
        lambda key: stored[key][0],
    )
    db = SessionLocal()
    suffix = uuid.uuid4().hex[:10]
    category = Category(code=f"evidence-upload-{suffix}", name_ar="ملفات الأدلة")
    organization = Organization(
        legal_name=f"مصنع رفع الأدلة {suffix}",
        organization_type="manufacturer",
        country_code="DZ",
        status="approved",
    )
    db.add_all([category, organization])
    db.flush()
    product = Product(
        organization_id=organization.id,
        category_id=category.id,
        product_name=f"منتج الأدلة {suffix}",
        status="published",
    )
    db.add(product)
    db.flush()
    variant = ProductVariant(product_id=product.id, variant_name="عبوة")
    db.add(variant)
    db.flush()
    batch = Batch(
        variant_id=variant.id,
        manufacturer_id=organization.id,
        batch_number=f"UPLOAD-{suffix}",
        status="pending",
    )
    db.add(batch)
    db.flush()
    user = OrganizationUser(
        organization_id=organization.id,
        email=f"evidence-{suffix}@example.dz",
        password_hash=PasswordHash.recommended().hash("Evidence-Test-Password-44!"),
        role="organization_admin",
        status="approved",
        email_verified=True,
    )
    db.add(user)
    db.commit()
    organization_id, product_id, category_id = organization.id, product.id, category.id
    variant_id, batch_id, user_id = variant.id, batch.id, user.id
    token = create_access_token(user)
    db.close()

    evidence_id = None
    payload = b"%PDF-1.7\nprivate test document"
    try:
        with TestClient(app) as client:
            uploaded = client.post(
                f"/api/v1/batches/{batch_id}/evidence/me/upload",
                headers={"Authorization": f"Bearer {token}"},
                data={"evidence_type": "certificate"},
                files={"file": ("original-name.pdf", payload, "application/pdf")},
            )
            assert uploaded.status_code == 201, uploaded.text
            result = uploaded.json()["data"]
            evidence_id = uuid.UUID(result["id"])
            assert result["verification_status"] == "pending"
            assert result["file_sha256"]
            assert len(stored) == 1

            db = SessionLocal()
            evidence = db.get(EvidenceRecord, evidence_id)
            storage_key = evidence.file_storage_key
            assert storage_key.startswith("evidence/")
            assert evidence.file_content_type == "application/pdf"
            assert evidence.file_size_bytes == len(payload)
            assert evidence.file_sha256
            db.close()

            no_admin = client.get(f"/api/v1/admin/reviews/evidence/{evidence_id}/file")
            assert no_admin.status_code == 401
            download = client.get(
                f"/api/v1/admin/reviews/evidence/{evidence_id}/file",
                headers={"X-Admin-Key": "private-evidence-admin-test-key"},
            )
            assert download.status_code == 200
            assert download.content == payload
            assert download.headers["content-disposition"].endswith(f"evidence-{evidence_id}.pdf\"")
            assert download.headers["cache-control"] == "no-store"

            # A corrupted object must never be served as if it matched the uploaded evidence.
            stored[storage_key] = (payload + b"tampered", "application/pdf")
            corrupted = client.get(
                f"/api/v1/admin/reviews/evidence/{evidence_id}/file",
                headers={"X-Admin-Key": "private-evidence-admin-test-key"},
            )
            assert corrupted.status_code == 503
            assert "سلامة الملف المخزن" in corrupted.text

            rejected = client.post(
                f"/api/v1/batches/{batch_id}/evidence/me/upload",
                headers={"Authorization": f"Bearer {token}"},
                data={"evidence_type": "certificate"},
                files={"file": ("spoof.pdf", b"<html>fake pdf</html>", "application/pdf")},
            )
            assert rejected.status_code == 415
            assert len(stored) == 1
    finally:
        cleanup = SessionLocal()
        if evidence_id:
            cleanup.query(EvidenceRecord).filter(EvidenceRecord.id == evidence_id).delete(synchronize_session=False)
        cleanup.query(BatchAuditLog).filter(BatchAuditLog.batch_id == batch_id).delete(synchronize_session=False)
        cleanup.query(Batch).filter(Batch.id == batch_id).delete(synchronize_session=False)
        cleanup.query(OrganizationUser).filter(OrganizationUser.id == user_id).delete(synchronize_session=False)
        cleanup.query(ProductVariant).filter(ProductVariant.id == variant_id).delete(synchronize_session=False)
        cleanup.query(Product).filter(Product.id == product_id).delete(synchronize_session=False)
        cleanup.query(Organization).filter(Organization.id == organization_id).delete(synchronize_session=False)
        cleanup.query(Category).filter(Category.id == category_id).delete(synchronize_session=False)
        cleanup.commit()
        cleanup.close()
