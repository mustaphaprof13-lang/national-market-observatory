import uuid

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.security import require_admin
from app.main import app


ADMIN_ROUTES = [
    ("GET", "/api/v1/organizations/admin/pending", None),
    ("GET", "/api/v1/organizations/admin/audit", None),
    ("PATCH", f"/api/v1/organizations/{uuid.uuid4()}/review", {"status": "approved"}),
    ("GET", "/api/v1/auth/admin/pending", None),
    ("PATCH", f"/api/v1/auth/admin/{uuid.uuid4()}/review", {"status": "approved"}),
    ("GET", "/api/v1/products/admin/pending", None),
    ("POST", "/api/v1/products/admin/submit", {
        "organization_id": str(uuid.uuid4()),
        "category_id": str(uuid.uuid4()),
        "product_name": "منتج اختبار حماية الإدارة",
    }),
    ("GET", "/api/v1/products/admin/audit", None),
    ("PATCH", f"/api/v1/products/{uuid.uuid4()}/review", {"status": "published"}),
    ("GET", "/api/v1/admin/reviews/batches/pending", None),
    ("PATCH", f"/api/v1/admin/reviews/batches/{uuid.uuid4()}", {"status": "registered"}),
    ("GET", "/api/v1/admin/reviews/evidence/pending", None),
    ("GET", f"/api/v1/admin/reviews/evidence/{uuid.uuid4()}/file", None),
    ("PATCH", f"/api/v1/admin/reviews/evidence/{uuid.uuid4()}", {"status": "verified"}),
    ("GET", "/api/v1/admin/reviews/audit", None),
    # Legacy batch administration endpoints are still mounted under /batches.
    ("POST", "/api/v1/batches/admin/submit", {"variant_id": str(uuid.uuid4()), "batch_number": "AUTH-CHECK"}),
    ("GET", "/api/v1/batches/admin/pending", None),
    ("PATCH", f"/api/v1/batches/{uuid.uuid4()}/review", {"status": "registered"}),
    ("POST", f"/api/v1/batches/{uuid.uuid4()}/evidence/admin/submit", {"evidence_type": "certificate"}),
    ("PATCH", f"/api/v1/batches/evidence/{uuid.uuid4()}/review", {"status": "verified"}),
    ("GET", "/api/v1/batches/admin/audit", None),
    ("POST", "/api/v1/accreditations/admin/submit", {
        "organization_id": str(uuid.uuid4()),
        "accreditation_number": "AUTH-ACC",
        "accreditation_body": "جهة اعتماد اختبارية",
        "scope": "اختبارات مطابقة",
        "issue_date": "2025-01-01",
        "expiry_date": "2030-01-01",
    }),
    ("GET", "/api/v1/accreditations/admin/pending", None),
    ("PATCH", f"/api/v1/accreditations/{uuid.uuid4()}/review", {"status": "verified"}),
    ("GET", "/api/v1/accreditations/admin/audit", None),
]


@pytest.mark.parametrize("method,path,payload", ADMIN_ROUTES)
@pytest.mark.parametrize("admin_header", [None, "wrong-admin-key"])
def test_admin_routes_reject_missing_or_invalid_admin_key(
    monkeypatch, method, path, payload, admin_header
):
    monkeypatch.setattr(settings, "admin_api_key", "test-admin-key-for-route-auth")
    headers = {}
    if admin_header is not None:
        headers["X-Admin-Key"] = admin_header

    with TestClient(app) as client:
        response = client.request(method, path, json=payload, headers=headers)

    assert response.status_code == 401, response.text


def test_admin_routes_fail_closed_when_admin_key_is_not_configured(monkeypatch):
    monkeypatch.setattr(settings, "admin_api_key", "")

    with TestClient(app) as client:
        response = client.get("/api/v1/admin/reviews/batches/pending")

    assert response.status_code == 503


def test_non_ascii_invalid_admin_key_is_rejected_without_server_error(monkeypatch):
    monkeypatch.setattr(settings, "admin_api_key", "test-admin-key-for-route-auth")

    with pytest.raises(HTTPException) as exc:
        require_admin(x_admin_key="clé-admin-incorrect")

    assert exc.value.status_code == 401
