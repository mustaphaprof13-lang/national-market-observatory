import uuid

import pytest
from fastapi.testclient import TestClient

from app.db.session import Base, SessionLocal, engine
from app.main import app
from app.models.catalog import Batch, Category, EvidenceRecord, Product, ProductVariant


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

    batch_id = batch.id
    variant_id = variant.id
    product_id = product.id
    category_id = category.id
    try:
        yield batch_id
    finally:
        db.query(EvidenceRecord).filter(EvidenceRecord.subject_id == batch_id).delete(synchronize_session=False)
        db.query(Batch).filter(Batch.id == batch_id).delete(synchronize_session=False)
        db.query(ProductVariant).filter(ProductVariant.id == variant_id).delete(synchronize_session=False)
        db.query(Product).filter(Product.id == product_id).delete(synchronize_session=False)
        db.query(Category).filter(Category.id == category_id).delete(synchronize_session=False)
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
        response = client.get(f"/api/v1/batches/{published_batch}/verification")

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
