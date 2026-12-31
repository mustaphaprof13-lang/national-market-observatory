import uuid
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.db.session import Base, SessionLocal, engine
from app.main import app
from app.models.catalog import Batch, Category, EvidenceRecord, Product, ProductVariant
from app.models.organization import Organization
from app.models.accreditation import LaboratoryAccreditation
from app.models.accreditation_audit import AccreditationAuditLog


@pytest.fixture
def published_batch():
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    suffix = uuid.uuid4().hex[:12]
    category = Category(code=f"test-{suffix}", name_ar="تصنيف اختباري")
    db.add(category)
    db.flush()

    product = Product(
        category_id=category.id,
        product_name="منتج اختباري",
        country_of_origin="DZ",
        status="published",
    )
    db.add(product)
    db.flush()

    variant = ProductVariant(
        product_id=product.id,
        variant_name="عبوة اختبارية",
        net_quantity=500,
        unit_code="g",
    )
    db.add(variant)
    db.flush()

    batch = Batch(
        variant_id=variant.id,
        batch_number=f"BATCH-{suffix}",
        status="registered",
    )
    db.add(batch)
    db.flush()

    db.add_all([
        EvidenceRecord(
            evidence_type="lab_report",
            subject_type="batch",
            subject_id=batch.id,
            verification_status="verified",
            file_storage_key="private/verified-report.pdf",
        ),
        EvidenceRecord(
            evidence_type="supplier_document",
            subject_type="batch",
            subject_id=batch.id,
            verification_status="pending",
            file_storage_key="private/pending-document.pdf",
        ),
    ])
    db.commit()

    fixture_data = {
        "id": batch.id,
        "number": batch.batch_number,
        "variant_id": variant.id,
        "product_id": product.id,
        "category_id": category.id,
    }
    try:
        yield fixture_data
    finally:
        db.query(EvidenceRecord).filter(EvidenceRecord.subject_id == fixture_data["id"]).delete(synchronize_session=False)
        db.query(Batch).filter(Batch.variant_id == fixture_data["variant_id"]).delete(synchronize_session=False)
        db.query(ProductVariant).filter(ProductVariant.id == fixture_data["variant_id"]).delete(synchronize_session=False)
        db.query(Product).filter(Product.id == fixture_data["product_id"]).delete(synchronize_session=False)
        db.query(Category).filter(Category.id == fixture_data["category_id"]).delete(synchronize_session=False)
        db.commit()
        db.close()


def test_health_endpoint():
    with TestClient(app) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["success"] is True
    assert response.json()["data"]["status"] == "ok"


def test_categories_endpoint_returns_successful_list():
    with TestClient(app) as client:
        response = client.get("/api/v1/categories")

    assert response.status_code == 200
    payload = response.json()
    assert payload["success"] is True
    assert isinstance(payload["data"], list)


def test_products_endpoint_returns_pagination_metadata():
    with TestClient(app) as client:
        response = client.get("/api/v1/products?limit=5&offset=0")

    assert response.status_code == 200
    payload = response.json()
    assert payload["success"] is True
    assert isinstance(payload["data"], list)
    assert payload["meta"]["limit"] == 5
    assert payload["meta"]["offset"] == 0


def test_products_endpoint_rejects_invalid_pagination():
    with TestClient(app) as client:
        response = client.get("/api/v1/products?limit=500")

    assert response.status_code == 422


def test_missing_product_returns_404():
    missing_id = "00000000-0000-0000-0000-000000000000"
    with TestClient(app) as client:
        response = client.get(f"/api/v1/products/{missing_id}")

    assert response.status_code == 404


def test_batch_verification_returns_public_record_without_private_file_paths(published_batch):
    with TestClient(app) as client:
        response = client.get(f"/api/v1/batches/{published_batch['id']}/verification")

    assert response.status_code == 200
    payload = response.json()
    assert payload["success"] is True
    assert payload["data"]["record_state"] == "record_found"
    assert len(payload["data"]["verified_evidence"]) == 1
    assert payload["data"]["verified_evidence"][0]["type"] == "lab_report"
    assert "file_storage_key" not in response.text
    assert "private/" not in response.text


def test_batch_verification_hides_unknown_records():
    missing_id = uuid.uuid4()
    with TestClient(app) as client:
        response = client.get(f"/api/v1/batches/{missing_id}/verification")

    assert response.status_code == 404


def test_batch_can_be_verified_by_printed_batch_number(published_batch):
    with TestClient(app) as client:
        response = client.get(
            "/api/v1/batches/verification",
            params={"batch_number": published_batch["number"]},
        )

    assert response.status_code == 200
    assert response.json()["data"]["batch"]["batch_number"] == published_batch["number"]
    assert response.json()["data"]["record_state"] == "record_found"


def test_registered_batch_number_unique_constraint_rejects_duplicate(published_batch):
    from sqlalchemy.exc import IntegrityError

    db = SessionLocal()
    duplicate = Batch(
        variant_id=published_batch["variant_id"],
        batch_number=published_batch["number"],
        status="registered",
    )
    db.add(duplicate)
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()
    db.close()


def test_batch_number_lookup_rejects_blank_values():
    with TestClient(app) as client:
        response = client.get("/api/v1/batches/verification?batch_number=%20%20")

    assert response.status_code == 422


def test_organization_registration_is_pending_and_not_publicly_listed():
    legal_name = f"مؤسسة اختبار {uuid.uuid4().hex[:10]}"
    payload = {
        "legal_name": legal_name,
        "trade_name": "اسم تجاري اختباري",
        "organization_type": "manufacturer",
        "country_code": "dz",
    }

    with TestClient(app) as client:
        submitted = client.post("/api/v1/organizations", json=payload)
        directory = client.get("/api/v1/organizations")

    assert submitted.status_code == 201
    submitted_data = submitted.json()["data"]
    assert submitted_data["status"] == "pending"
    assert submitted_data["legal_name"] == legal_name
    assert all(item["legal_name"] != legal_name for item in directory.json()["data"])

    db = SessionLocal()
    try:
        from app.models.organization import Organization
        db.query(Organization).filter(Organization.id == uuid.UUID(submitted_data["id"])).delete()
        db.commit()
    finally:
        db.close()


def test_organization_registration_rejects_unknown_type():
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/organizations",
            json={
                "legal_name": f"مؤسسة غير صالحة {uuid.uuid4().hex[:8]}",
                "organization_type": "unknown_type",
                "country_code": "DZ",
            },
        )

    assert response.status_code == 422


def test_organization_registration_rejects_duplicate_legal_name():
    from app.models.organization import Organization

    legal_name = f"مؤسسة مكررة {uuid.uuid4().hex[:8]}"
    db = SessionLocal()
    organization = Organization(
        legal_name=legal_name,
        organization_type="manufacturer",
        country_code="DZ",
        status="pending",
    )
    db.add(organization)
    db.commit()
    organization_id = organization.id
    db.close()

    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/v1/organizations",
                json={
                    "legal_name": legal_name,
                    "organization_type": "manufacturer",
                    "country_code": "DZ",
                },
            )
        assert response.status_code == 409
    finally:
        cleanup = SessionLocal()
        cleanup.query(Organization).filter(Organization.id == organization_id).delete()
        cleanup.commit()
        cleanup.close()



def test_public_products_require_organization_approval():
    db = SessionLocal()
    suffix = uuid.uuid4().hex[:10]
    category = Category(code=f"approval-{suffix}", name_ar="تصنيف الاعتماد")
    pending_org = Organization(
        legal_name=f"مؤسسة قيد الاعتماد {suffix}",
        organization_type="manufacturer",
        country_code="DZ",
        status="pending",
    )
    approved_org = Organization(
        legal_name=f"مؤسسة معتمدة {suffix}",
        organization_type="manufacturer",
        country_code="DZ",
        status="approved",
    )
    db.add_all([category, pending_org, approved_org])
    db.flush()

    pending_product = Product(
        organization_id=pending_org.id,
        category_id=category.id,
        product_name=f"منتج غير معتمد {suffix}",
        status="published",
    )
    approved_product = Product(
        organization_id=approved_org.id,
        category_id=category.id,
        product_name=f"منتج معتمد {suffix}",
        status="published",
    )
    db.add_all([pending_product, approved_product])
    db.commit()
    pending_product_id = pending_product.id
    approved_product_id = approved_product.id
    category_id = category.id
    pending_org_id = pending_org.id
    approved_org_id = approved_org.id
    db.close()

    try:
        with TestClient(app) as client:
            listing = client.get("/api/v1/products")
            hidden_detail = client.get(f"/api/v1/products/{pending_product_id}")
            visible_detail = client.get(f"/api/v1/products/{approved_product_id}")

        listed_ids = {item["id"] for item in listing.json()["data"]}
        assert str(pending_product_id) not in listed_ids
        assert str(approved_product_id) in listed_ids
        assert hidden_detail.status_code == 404
        assert visible_detail.status_code == 200
    finally:
        cleanup = SessionLocal()
        cleanup.query(Product).filter(
            Product.id.in_([pending_product_id, approved_product_id])
        ).delete(synchronize_session=False)
        cleanup.query(Organization).filter(
            Organization.id.in_([pending_org_id, approved_org_id])
        ).delete(synchronize_session=False)
        cleanup.query(Category).filter(Category.id == category_id).delete()
        cleanup.commit()
        cleanup.close()



def test_organization_admin_review_requires_valid_key(monkeypatch):
    monkeypatch.setattr(settings, "admin_api_key", "test-admin-secret")
    with TestClient(app) as client:
        missing_key = client.get("/api/v1/organizations/admin/pending")
        wrong_key = client.get(
            "/api/v1/organizations/admin/pending",
            headers={"X-Admin-Key": "wrong-secret"},
        )
        audit_without_key = client.get("/api/v1/organizations/admin/audit")
    assert missing_key.status_code == 401
    assert wrong_key.status_code == 401
    assert audit_without_key.status_code == 401


def test_admin_can_review_pending_organization_and_publish_it(monkeypatch):
    monkeypatch.setattr(settings, "admin_api_key", "test-admin-secret")
    db = SessionLocal()
    organization = Organization(
        legal_name=f"مؤسسة مراجعة {uuid.uuid4().hex[:10]}",
        organization_type="manufacturer",
        country_code="DZ",
        status="pending",
    )
    db.add(organization)
    db.commit()
    organization_id = organization.id
    legal_name = organization.legal_name
    db.close()

    try:
        with TestClient(app) as client:
            headers = {"X-Admin-Key": "test-admin-secret"}
            pending = client.get("/api/v1/organizations/admin/pending", headers=headers)
            reviewed = client.patch(
                f"/api/v1/organizations/{organization_id}/review",
                json={"status": "approved"},
                headers=headers,
            )
            directory = client.get("/api/v1/organizations")
            audit = client.get("/api/v1/organizations/admin/audit", headers=headers)

        assert pending.status_code == 200
        assert any(item["id"] == str(organization_id) for item in pending.json()["data"])
        assert reviewed.status_code == 200
        assert reviewed.json()["data"]["status"] == "approved"
        assert any(item["legal_name"] == legal_name for item in directory.json()["data"])
        assert audit.status_code == 200
        matching_events = [
            item for item in audit.json()["data"]
            if item["organization_id"] == str(organization_id)
        ]
        assert len(matching_events) == 1
        assert matching_events[0]["actor"] == "admin"
        assert matching_events[0]["action"] == "organization_review"
        assert matching_events[0]["previous_status"] == "pending"
        assert matching_events[0]["new_status"] == "approved"
    finally:
        cleanup = SessionLocal()
        cleanup.query(Organization).filter(Organization.id == organization_id).delete()
        cleanup.commit()
        cleanup.close()


def test_admin_cannot_review_organization_twice(monkeypatch):
    monkeypatch.setattr(settings, "admin_api_key", "test-admin-secret")
    db = SessionLocal()
    organization = Organization(
        legal_name=f"مؤسسة قرار نهائي {uuid.uuid4().hex[:10]}",
        organization_type="manufacturer",
        country_code="DZ",
        status="pending",
    )
    db.add(organization)
    db.commit()
    organization_id = organization.id
    db.close()

    try:
        with TestClient(app) as client:
            headers = {"X-Admin-Key": "test-admin-secret"}
            first = client.patch(
                f"/api/v1/organizations/{organization_id}/review",
                json={"status": "rejected"},
                headers=headers,
            )
            second = client.patch(
                f"/api/v1/organizations/{organization_id}/review",
                json={"status": "approved"},
                headers=headers,
            )
        assert first.status_code == 200
        assert first.json()["data"]["status"] == "rejected"
        assert second.status_code == 404

        audit = client.get(
            "/api/v1/organizations/admin/audit",
            headers=headers,
        )
        organization_events = [
            item for item in audit.json()["data"]
            if item["organization_id"] == str(organization_id)
        ]
        assert audit.status_code == 200
        assert len(organization_events) == 1
        assert organization_events[0]["new_status"] == "rejected"
    finally:
        cleanup = SessionLocal()
        cleanup.query(Organization).filter(Organization.id == organization_id).delete()
        cleanup.commit()
        cleanup.close()


def test_product_submission_requires_admin_key(monkeypatch):
    monkeypatch.setattr(settings, "admin_api_key", "test-admin-secret")
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/products/admin/submit",
            json={
                "organization_id": str(uuid.uuid4()),
                "category_id": str(uuid.uuid4()),
                "product_name": "منتج تجريبي",
                "country_of_origin": "DZ",
            },
        )
    assert response.status_code == 401


def test_only_approved_organizations_can_submit_products(monkeypatch):
    monkeypatch.setattr(settings, "admin_api_key", "test-admin-secret")
    db = SessionLocal()
    suffix = uuid.uuid4().hex[:10]
    category = Category(code=f"product-pending-{suffix}", name_ar="تصنيف منتج")
    organization = Organization(
        legal_name=f"مؤسسة غير معتمدة {suffix}",
        organization_type="manufacturer",
        country_code="DZ",
        status="pending",
    )
    db.add_all([category, organization])
    db.commit()
    category_id = category.id
    organization_id = organization.id
    db.close()

    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/v1/products/admin/submit",
                headers={"X-Admin-Key": "test-admin-secret"},
                json={
                    "organization_id": str(organization_id),
                    "category_id": str(category_id),
                    "product_name": "منتج مؤسسة غير معتمدة",
                    "country_of_origin": "DZ",
                },
            )
        assert response.status_code == 400
    finally:
        cleanup = SessionLocal()
        cleanup.query(Organization).filter(Organization.id == organization_id).delete()
        cleanup.query(Category).filter(Category.id == category_id).delete()
        cleanup.commit()
        cleanup.close()


def test_product_submission_review_and_audit_workflow(monkeypatch):
    monkeypatch.setattr(settings, "admin_api_key", "test-admin-secret")
    db = SessionLocal()
    suffix = uuid.uuid4().hex[:10]
    category = Category(code=f"product-review-{suffix}", name_ar="تصنيف مراجعة")
    organization = Organization(
        legal_name=f"مؤسسة منتج معتمدة {suffix}",
        organization_type="manufacturer",
        country_code="DZ",
        status="approved",
    )
    db.add_all([category, organization])
    db.commit()
    category_id = category.id
    organization_id = organization.id
    db.close()

    product_id = None
    try:
        with TestClient(app) as client:
            headers = {"X-Admin-Key": "test-admin-secret"}
            submitted = client.post(
                "/api/v1/products/admin/submit",
                headers=headers,
                json={
                    "organization_id": str(organization_id),
                    "category_id": str(category_id),
                    "product_name": "منتج ينتظر الاعتماد",
                    "description": "وصف اختباري",
                    "country_of_origin": "dz",
                },
            )
            assert submitted.status_code == 201
            submitted_data = submitted.json()["data"]
            product_id = uuid.UUID(submitted_data["id"])
            assert submitted_data["status"] == "pending"

            pending = client.get("/api/v1/products/admin/pending", headers=headers)
            public_before = client.get("/api/v1/products")
            assert pending.status_code == 200
            assert any(item["id"] == str(product_id) for item in pending.json()["data"])
            assert str(product_id) not in {item["id"] for item in public_before.json()["data"]}

            reviewed = client.patch(
                f"/api/v1/products/{product_id}/review",
                headers=headers,
                json={"status": "published"},
            )
            public_after = client.get("/api/v1/products")
            audit = client.get("/api/v1/products/admin/audit", headers=headers)

        assert reviewed.status_code == 200
        assert reviewed.json()["data"]["status"] == "published"
        assert str(product_id) in {item["id"] for item in public_after.json()["data"]}
        assert audit.status_code == 200
        events = [item for item in audit.json()["data"] if item["product_id"] == str(product_id)]
        assert len(events) == 1
        assert events[0]["previous_status"] == "pending"
        assert events[0]["new_status"] == "published"
    finally:
        cleanup = SessionLocal()
        if product_id is not None:
            cleanup.query(Product).filter(Product.id == product_id).delete()
        cleanup.query(Organization).filter(Organization.id == organization_id).delete()
        cleanup.query(Category).filter(Category.id == category_id).delete()
        cleanup.commit()
        cleanup.close()


def test_batch_submission_requires_admin_key(published_batch, monkeypatch):
    monkeypatch.setattr(settings, "admin_api_key", "test-admin-secret")
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/batches/admin/submit",
            json={
                "variant_id": str(published_batch["variant_id"]),
                "batch_number": "NEW-BATCH-UNAUTHORIZED",
            },
        )
    assert response.status_code == 401


def test_batch_submission_review_and_evidence_workflow(published_batch, monkeypatch):
    monkeypatch.setattr(settings, "admin_api_key", "test-admin-secret")
    headers = {"X-Admin-Key": "test-admin-secret"}
    batch_id = None
    evidence_id = None

    with TestClient(app) as client:
        submitted = client.post(
            "/api/v1/batches/admin/submit",
            headers=headers,
            json={
                "variant_id": str(published_batch["variant_id"]),
                "batch_number": f"NEW-{uuid.uuid4().hex[:10]}",
                "production_date": "2026-01-10",
                "expiry_date": "2027-01-10",
            },
        )
        assert submitted.status_code == 201
        data = submitted.json()["data"]
        batch_id = uuid.UUID(data["id"])
        assert data["status"] == "pending"

        hidden = client.get(f"/api/v1/batches/{batch_id}/verification")
        pending = client.get("/api/v1/batches/admin/pending", headers=headers)
        assert hidden.status_code == 404
        assert pending.status_code == 200
        assert any(item["id"] == str(batch_id) for item in pending.json()["data"])

        approved = client.patch(
            f"/api/v1/batches/{batch_id}/review",
            headers=headers,
            json={"status": "registered"},
        )
        assert approved.status_code == 200
        assert approved.json()["data"]["status"] == "registered"

        evidence = client.post(
            f"/api/v1/batches/{batch_id}/evidence/admin/submit",
            headers=headers,
            json={"evidence_type": "certificate"},
        )
        assert evidence.status_code == 201
        evidence_data = evidence.json()["data"]
        evidence_id = uuid.UUID(evidence_data["id"])
        assert evidence_data["verification_status"] == "pending"
        assert "file_storage_key" not in evidence.text

        before_verification = client.get(f"/api/v1/batches/{batch_id}/verification")
        assert before_verification.status_code == 200
        assert before_verification.json()["data"]["verified_evidence"] == []

        verified = client.patch(
            f"/api/v1/batches/evidence/{evidence_id}/review",
            headers=headers,
            json={"status": "verified"},
        )
        after_verification = client.get(f"/api/v1/batches/{batch_id}/verification")
        audit = client.get("/api/v1/batches/admin/audit", headers=headers)

    assert verified.status_code == 200
    assert verified.json()["data"]["verification_status"] == "verified"
    assert len(after_verification.json()["data"]["verified_evidence"]) == 1
    assert audit.status_code == 200
    actions = {item["action"] for item in audit.json()["data"] if item["batch_id"] == str(batch_id)}
    assert {"batch_submission", "batch_review", "evidence_submission", "evidence_review"} <= actions


def test_batch_submission_rejects_expiry_before_production(published_batch, monkeypatch):
    monkeypatch.setattr(settings, "admin_api_key", "test-admin-secret")
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/batches/admin/submit",
            headers={"X-Admin-Key": "test-admin-secret"},
            json={
                "variant_id": str(published_batch["variant_id"]),
                "batch_number": "INVALID-DATES",
                "production_date": "2027-01-10",
                "expiry_date": "2026-01-10",
            },
        )
    assert response.status_code == 422


def test_batch_evidence_cannot_be_verified_before_batch_approval(published_batch, monkeypatch):
    monkeypatch.setattr(settings, "admin_api_key", "test-admin-secret")
    headers = {"X-Admin-Key": "test-admin-secret"}
    db = SessionLocal()
    batch = Batch(
        variant_id=published_batch["variant_id"],
        batch_number=f"PENDING-{uuid.uuid4().hex[:8]}",
        status="pending",
    )
    db.add(batch)
    db.flush()
    evidence = EvidenceRecord(
        evidence_type="lab_report",
        subject_type="batch",
        subject_id=batch.id,
        verification_status="pending",
    )
    db.add(evidence)
    db.commit()
    batch_id, evidence_id = batch.id, evidence.id
    db.close()

    try:
        with TestClient(app) as client:
            response = client.patch(
                f"/api/v1/batches/evidence/{evidence_id}/review",
                headers=headers,
                json={"status": "verified"},
            )
        assert response.status_code == 409
    finally:
        cleanup = SessionLocal()
        cleanup.query(EvidenceRecord).filter(EvidenceRecord.id == evidence_id).delete()
        cleanup.query(Batch).filter(Batch.id == batch_id).delete()
        cleanup.commit()
        cleanup.close()


def test_laboratory_accreditation_review_and_lab_evidence(published_batch, monkeypatch):
    monkeypatch.setattr(settings, "admin_api_key", "test-admin-secret")
    headers = {"X-Admin-Key": "test-admin-secret"}
    db = SessionLocal()
    suffix = uuid.uuid4().hex[:10]
    laboratory = Organization(
        legal_name=f"مخبر معتمد للاختبار {suffix}",
        trade_name="مخبر الاختبار",
        organization_type="laboratory",
        country_code="DZ",
        status="approved",
    )
    db.add(laboratory)
    db.commit()
    laboratory_id = laboratory.id
    db.close()

    accreditation_id = None
    evidence_id = None
    try:
        with TestClient(app) as client:
            submission = client.post(
                "/api/v1/accreditations/admin/submit",
                headers=headers,
                json={
                    "organization_id": str(laboratory_id),
                    "accreditation_number": f"ACC-{suffix}",
                    "accreditation_body": "جهة اعتماد اختبارية",
                    "scope": "تحاليل مطابقة المنتجات الغذائية",
                    "issue_date": "2025-01-01",
                    "expiry_date": "2030-01-01",
                },
            )
            assert submission.status_code == 201
            accreditation_id = uuid.UUID(submission.json()["data"]["id"])
            assert submission.json()["data"]["status"] == "pending"

            public_before = client.get("/api/v1/accreditations")
            pending = client.get("/api/v1/accreditations/admin/pending", headers=headers)
            assert public_before.status_code == 200
            assert str(accreditation_id) not in {item["id"] for item in public_before.json()["data"]}
            assert any(item["id"] == str(accreditation_id) for item in pending.json()["data"])

            approved = client.patch(
                f"/api/v1/accreditations/{accreditation_id}/review",
                headers=headers,
                json={"status": "verified"},
            )
            public_after = client.get("/api/v1/accreditations")
            assert approved.status_code == 200
            assert approved.json()["data"]["is_current"] is True
            assert str(accreditation_id) in {item["id"] for item in public_after.json()["data"]}

            evidence = client.post(
                f"/api/v1/batches/{published_batch['id']}/evidence/admin/submit",
                headers=headers,
                json={
                    "evidence_type": "lab_report",
                    "source_organization_id": str(laboratory_id),
                },
            )
            assert evidence.status_code == 201
            evidence_id = uuid.UUID(evidence.json()["data"]["id"])
            assert evidence.json()["data"]["verification_status"] == "pending"

            evidence_review = client.patch(
                f"/api/v1/batches/evidence/{evidence_id}/review",
                headers=headers,
                json={"status": "verified"},
            )
            public_batch = client.get(f"/api/v1/batches/{published_batch['id']}/verification")
            audit = client.get("/api/v1/accreditations/admin/audit", headers=headers)

        assert evidence_review.status_code == 200
        lab_reports = [
            item for item in public_batch.json()["data"]["verified_evidence"]
            if item.get("accreditation_number") == f"ACC-{suffix}"
        ]
        assert len(lab_reports) == 1
        assert lab_reports[0]["type"] == "lab_report"
        assert lab_reports[0]["issuer"] == "مخبر الاختبار"
        assert lab_reports[0]["accreditation_body"] == "جهة اعتماد اختبارية"
        assert audit.status_code == 200
        events = [
            item for item in audit.json()["data"]
            if item["accreditation_id"] == str(accreditation_id)
        ]
        assert {item["action"] for item in events} == {
            "accreditation_submission", "accreditation_review"
        }
    finally:
        cleanup = SessionLocal()
        if evidence_id is not None:
            cleanup.query(EvidenceRecord).filter(EvidenceRecord.id == evidence_id).delete()
        if accreditation_id is not None:
            cleanup.query(AccreditationAuditLog).filter(
                AccreditationAuditLog.accreditation_id == accreditation_id
            ).delete()
            cleanup.query(LaboratoryAccreditation).filter(
                LaboratoryAccreditation.id == accreditation_id
            ).delete()
        cleanup.query(Organization).filter(Organization.id == laboratory_id).delete()
        cleanup.commit()
        cleanup.close()


def test_lab_report_requires_current_accredited_laboratory(published_batch, monkeypatch):
    monkeypatch.setattr(settings, "admin_api_key", "test-admin-secret")
    db = SessionLocal()
    laboratory = Organization(
        legal_name=f"مخبر بلا اعتماد {uuid.uuid4().hex[:10]}",
        organization_type="laboratory",
        country_code="DZ",
        status="approved",
    )
    db.add(laboratory)
    db.commit()
    laboratory_id = laboratory.id
    db.close()

    try:
        with TestClient(app) as client:
            response = client.post(
                f"/api/v1/batches/{published_batch['id']}/evidence/admin/submit",
                headers={"X-Admin-Key": "test-admin-secret"},
                json={
                    "evidence_type": "lab_report",
                    "source_organization_id": str(laboratory_id),
                },
            )
        assert response.status_code == 400
        assert "اعتمادًا ساريًا" in response.json()["detail"]
    finally:
        cleanup = SessionLocal()
        cleanup.query(Organization).filter(Organization.id == laboratory_id).delete()
        cleanup.commit()
        cleanup.close()


def test_accreditation_submission_rejects_non_laboratory_organization(monkeypatch):
    monkeypatch.setattr(settings, "admin_api_key", "test-admin-secret")
    db = SessionLocal()
    organization = Organization(
        legal_name=f"موزع وليس مخبر {uuid.uuid4().hex[:10]}",
        organization_type="distributor",
        country_code="DZ",
        status="approved",
    )
    db.add(organization)
    db.commit()
    organization_id = organization.id
    db.close()

    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/v1/accreditations/admin/submit",
                headers={"X-Admin-Key": "test-admin-secret"},
                json={
                    "organization_id": str(organization_id),
                    "accreditation_number": f"NOTLAB-{uuid.uuid4().hex[:8]}",
                    "accreditation_body": "جهة اعتماد",
                    "scope": "نطاق اختبار",
                    "issue_date": "2025-01-01",
                    "expiry_date": "2030-01-01",
                },
            )
        assert response.status_code == 400
    finally:
        cleanup = SessionLocal()
        cleanup.query(Organization).filter(Organization.id == organization_id).delete()
        cleanup.commit()
        cleanup.close()


def test_admin_batch_review_rejects_duplicate_number_across_variants_of_same_product(
    published_batch, monkeypatch
):
    monkeypatch.setattr(settings, "admin_api_key", "test-admin-key-for-batch-review")
    db = SessionLocal()
    variant = ProductVariant(
        product_id=published_batch["product_id"],
        variant_name="عبوة ثانية للاختبار",
    )
    db.add(variant)
    db.flush()
    pending_batch = Batch(
        variant_id=variant.id,
        batch_number=published_batch["number"],
        status="pending",
    )
    db.add(pending_batch)
    db.commit()
    variant_id = variant.id
    pending_batch_id = pending_batch.id
    db.close()

    try:
        with TestClient(app) as client:
            response = client.patch(
                f"/api/v1/admin/reviews/batches/{pending_batch_id}",
                headers={"X-Admin-Key": "test-admin-key-for-batch-review"},
                json={"status": "registered"},
            )
        assert response.status_code == 409
    finally:
        cleanup = SessionLocal()
        cleanup.query(Batch).filter(Batch.id == pending_batch_id).delete(
            synchronize_session=False
        )
        cleanup.query(ProductVariant).filter(ProductVariant.id == variant_id).delete(
            synchronize_session=False
        )
        cleanup.commit()
        cleanup.close()


def test_legacy_admin_batch_review_rejects_duplicate_number_across_variants(
    published_batch, monkeypatch
):
    monkeypatch.setattr(settings, "admin_api_key", "test-admin-key-for-legacy-review")
    db = SessionLocal()
    variant = ProductVariant(
        product_id=published_batch["product_id"],
        variant_name="عبوة ثالثة للاختبار",
    )
    db.add(variant)
    db.flush()
    pending_batch = Batch(
        variant_id=variant.id,
        batch_number=published_batch["number"],
        status="pending",
    )
    db.add(pending_batch)
    db.commit()
    variant_id, batch_id = variant.id, pending_batch.id
    db.close()

    try:
        with TestClient(app) as client:
            response = client.patch(
                f"/api/v1/batches/{batch_id}/review",
                headers={"X-Admin-Key": "test-admin-key-for-legacy-review"},
                json={"status": "registered"},
            )
        assert response.status_code == 409
    finally:
        cleanup = SessionLocal()
        cleanup.query(Batch).filter(Batch.id == batch_id).delete(synchronize_session=False)
        cleanup.query(ProductVariant).filter(ProductVariant.id == variant_id).delete(
            synchronize_session=False
        )
        cleanup.commit()
        cleanup.close()


def test_legacy_evidence_review_rechecks_current_laboratory_accreditation(
    published_batch, monkeypatch
):
    monkeypatch.setattr(settings, "admin_api_key", "test-admin-key-for-legacy-evidence")
    db = SessionLocal()
    laboratory = Organization(
        legal_name=f"مخبر بلا اعتماد عند المراجعة {uuid.uuid4().hex[:8]}",
        organization_type="laboratory",
        country_code="DZ",
        status="approved",
    )
    db.add(laboratory)
    db.flush()
    evidence = EvidenceRecord(
        evidence_type="lab_report",
        subject_type="batch",
        subject_id=published_batch["id"],
        source_organization_id=laboratory.id,
        verification_status="pending",
    )
    db.add(evidence)
    db.commit()
    laboratory_id, evidence_id = laboratory.id, evidence.id
    db.close()

    try:
        with TestClient(app) as client:
            response = client.patch(
                f"/api/v1/batches/evidence/{evidence_id}/review",
                headers={"X-Admin-Key": "test-admin-key-for-legacy-evidence"},
                json={"status": "verified"},
            )
        assert response.status_code == 409
        assert "اعتماد المخبر غير ساري" in response.json()["detail"]
    finally:
        cleanup = SessionLocal()
        cleanup.query(EvidenceRecord).filter(EvidenceRecord.id == evidence_id).delete(
            synchronize_session=False
        )
        cleanup.query(Organization).filter(Organization.id == laboratory_id).delete(
            synchronize_session=False
        )
        cleanup.commit()
        cleanup.close()


def test_batch_verification_hides_batches_of_unapproved_organizations(published_batch):
    db = SessionLocal()
    organization = Organization(
        legal_name=f"مؤسسة مرفوضة {uuid.uuid4().hex[:8]}",
        organization_type="manufacturer",
        country_code="DZ",
        status="rejected",
    )
    db.add(organization)
    db.flush()
    product = db.get(Product, published_batch["product_id"])
    product.organization_id = organization.id
    db.commit()
    organization_id = organization.id
    db.close()

    try:
        with TestClient(app) as client:
            by_id = client.get(
                f"/api/v1/batches/{published_batch['id']}/verification"
            )
            by_number = client.get(
                "/api/v1/batches/verification",
                params={"batch_number": published_batch["number"]},
            )
        assert by_id.status_code == 404
        assert by_number.status_code == 404
    finally:
        cleanup = SessionLocal()
        product = cleanup.get(Product, published_batch["product_id"])
        if product is not None:
            product.organization_id = None
            cleanup.flush()
        cleanup.query(Organization).filter(Organization.id == organization_id).delete(
            synchronize_session=False
        )
        cleanup.commit()
        cleanup.close()


def test_admin_review_rejects_case_insensitive_duplicate_registered_batch_number(
    published_batch, monkeypatch
):
    monkeypatch.setattr(settings, "admin_api_key", "test-admin-key-normalized-batch")
    db = SessionLocal()
    variant = ProductVariant(
        product_id=published_batch["product_id"],
        variant_name="متغير برقم دفعة مكرر بحروف مختلفة",
    )
    db.add(variant)
    db.flush()
    pending_batch = Batch(
        variant_id=variant.id,
        batch_number=f"  {published_batch['number'].swapcase()}  ",
        status="pending",
    )
    db.add(pending_batch)
    db.commit()
    batch_id, variant_id = pending_batch.id, variant.id
    db.close()

    try:
        with TestClient(app) as client:
            response = client.patch(
                f"/api/v1/admin/reviews/batches/{batch_id}",
                headers={"X-Admin-Key": "test-admin-key-normalized-batch"},
                json={"status": "registered"},
            )
        assert response.status_code == 409
    finally:
        cleanup = SessionLocal()
        cleanup.query(Batch).filter(Batch.id == batch_id).delete(synchronize_session=False)
        cleanup.query(ProductVariant).filter(ProductVariant.id == variant_id).delete(
            synchronize_session=False
        )
        cleanup.commit()
        cleanup.close()


def test_batch_verification_number_lookup_ignores_case_and_outer_whitespace(
    published_batch,
):
    with TestClient(app) as client:
        response = client.get(
            "/api/v1/batches/verification",
            params={"batch_number": f"  {published_batch['number'].swapcase()}  "},
        )
    assert response.status_code == 200
    assert response.json()["data"]["batch"]["id"] == str(published_batch["id"])

def test_organization_legal_name_unique_index_normalizes_case_and_outer_whitespace():
    from sqlalchemy.exc import IntegrityError
    from app.models.organization import Organization

    base_name = f"Unique Org {uuid.uuid4().hex[:8]}"
    db = SessionLocal()
    original = Organization(
        legal_name=f"  {base_name}  ",
        organization_type="manufacturer",
        country_code="DZ",
        status="pending",
    )
    db.add(original)
    db.commit()
    original_id = original.id

    duplicate = Organization(
        legal_name=base_name.lower(),
        organization_type="manufacturer",
        country_code="DZ",
        status="pending",
    )
    db.add(duplicate)
    try:
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()
    finally:
        db.query(Organization).filter(Organization.id == original_id).delete()
        db.commit()
        db.close()


def test_organization_registration_api_rejects_case_and_whitespace_duplicate():
    from app.models.organization import Organization

    legal_name = f"شركة اختبار {uuid.uuid4().hex[:8]}"
    db = SessionLocal()
    original = Organization(
        legal_name=legal_name,
        organization_type="manufacturer",
        country_code="DZ",
        status="pending",
    )
    db.add(original)
    db.commit()
    original_id = original.id
    db.close()

    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/v1/organizations",
                json={
                    "legal_name": f"  {legal_name.upper()}  ",
                    "organization_type": "manufacturer",
                    "country_code": "DZ",
                },
            )
        assert response.status_code == 409
    finally:
        cleanup = SessionLocal()
        cleanup.query(Organization).filter(Organization.id == original_id).delete()
        cleanup.commit()
        cleanup.close()


def test_admin_can_revoke_verified_lab_accreditation_and_public_listing_hides_it(monkeypatch):
    Base.metadata.create_all(bind=engine)
    monkeypatch.setattr(settings, "admin_api_key", "test-admin-secret")
    suffix = uuid.uuid4().hex[:12]
    db = SessionLocal()
    organization = Organization(
        legal_name=f"مخبر سحب الاعتماد {suffix}",
        organization_type="laboratory",
        country_code="DZ",
        status="approved",
    )
    db.add(organization)
    db.flush()
    accreditation = LaboratoryAccreditation(
        organization_id=organization.id,
        accreditation_number=f"ACC-REVOKE-{suffix}",
        accreditation_body="هيئة اختبار",
        scope="اختبارات الجودة والسلامة",
        issue_date=date.today() - timedelta(days=30),
        expiry_date=date.today() + timedelta(days=365),
        status="verified",
    )
    db.add(accreditation)
    db.commit()
    accreditation_id = accreditation.id
    organization_id = organization.id
    db.close()

    try:
        with TestClient(app) as client:
            unauthorized = client.patch(
                f"/api/v1/accreditations/{accreditation_id}/revoke",
                json={"reason": "تعذر التحقق من شروط الاعتماد"},
            )
            revoked = client.patch(
                f"/api/v1/accreditations/{accreditation_id}/revoke",
                headers={"X-Admin-Key": "test-admin-secret"},
                json={"reason": "تعذر التحقق من شروط الاعتماد بعد إعادة التقييم"},
            )
            public_list = client.get("/api/v1/accreditations")

        assert unauthorized.status_code == 401
        assert revoked.status_code == 200
        assert revoked.json()["data"]["status"] == "revoked"
        assert revoked.json()["data"]["revoked_at"]
        assert revoked.json()["data"]["revocation_reason"] == "تعذر التحقق من شروط الاعتماد بعد إعادة التقييم"
        assert public_list.status_code == 200
        assert all(item["id"] != str(accreditation_id) for item in public_list.json()["data"])

        db = SessionLocal()
        audit = db.query(AccreditationAuditLog).filter(
            AccreditationAuditLog.accreditation_id == accreditation_id,
            AccreditationAuditLog.action == "accreditation_revoked",
        ).one()
        assert audit.previous_status == "verified"
        assert audit.new_status == "revoked"
        assert audit.reason == "تعذر التحقق من شروط الاعتماد بعد إعادة التقييم"
        db.close()
    finally:
        cleanup = SessionLocal()
        cleanup.query(AccreditationAuditLog).filter(
            AccreditationAuditLog.accreditation_id == accreditation_id
        ).delete(synchronize_session=False)
        cleanup.query(LaboratoryAccreditation).filter(
            LaboratoryAccreditation.id == accreditation_id
        ).delete(synchronize_session=False)
        cleanup.query(Organization).filter(
            Organization.id == organization_id
        ).delete(synchronize_session=False)
        cleanup.commit()
        cleanup.close()
