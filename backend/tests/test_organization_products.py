import uuid

from fastapi.testclient import TestClient
from pwdlib import PasswordHash

from app.core.config import settings
from app.db.session import SessionLocal
from app.main import app
from app.models.catalog import Category, Product
from app.models.organization import Organization
from app.models.organization_user import OrganizationUser
from app.api.routes.auth import create_access_token


def test_organization_product_endpoints_enforce_tenant_isolation(monkeypatch):
    monkeypatch.setattr(settings, "secret_key", "test-secret-key-with-enough-entropy-for-tenant-tests")
    db = SessionLocal()
    suffix = uuid.uuid4().hex[:10]
    category = Category(code=f"tenant-{suffix}", name_ar="تصنيف عزل المؤسسات")
    organization_a = Organization(
        legal_name=f"مؤسسة ألف {suffix}",
        organization_type="manufacturer",
        country_code="DZ",
        status="approved",
    )
    organization_b = Organization(
        legal_name=f"مؤسسة باء {suffix}",
        organization_type="manufacturer",
        country_code="DZ",
        status="approved",
    )
    db.add_all([category, organization_a, organization_b])
    db.flush()
    hasher = PasswordHash.recommended()
    user_a = OrganizationUser(
        organization_id=organization_a.id,
        email=f"a-{suffix}@example.dz",
        password_hash=hasher.hash("Test-Password-42!"),
        role="organization_admin",
        status="approved",
    )
    user_b = OrganizationUser(
        organization_id=organization_b.id,
        email=f"b-{suffix}@example.dz",
        password_hash=hasher.hash("Test-Password-42!"),
        role="organization_admin",
        status="approved",
    )
    db.add_all([user_a, user_b])
    db.commit()
    category_id = category.id
    organization_a_id, organization_b_id = organization_a.id, organization_b.id
    user_a_id, user_b_id = user_a.id, user_b.id
    token_a = create_access_token(user_a)
    token_b = create_access_token(user_b)
    db.close()

    created_product_id = None
    try:
        with TestClient(app) as client:
            headers_a = {"Authorization": f"Bearer {token_a}"}
            headers_b = {"Authorization": f"Bearer {token_b}"}

            created = client.post(
                "/api/v1/products/me",
                headers=headers_a,
                json={
                    "category_id": str(category_id),
                    "product_name": "منتج المؤسسة ألف",
                    "country_of_origin": "dz",
                },
            )
            assert created.status_code == 201
            created_product_id = uuid.UUID(created.json()["data"]["id"])
            assert created.json()["data"]["organization_id"] == str(organization_a_id)
            assert created.json()["data"]["status"] == "pending"

            listing_a = client.get("/api/v1/products/me", headers=headers_a)
            listing_b = client.get("/api/v1/products/me", headers=headers_b)
            assert listing_a.status_code == 200
            assert str(created_product_id) in {item["id"] for item in listing_a.json()["data"]}
            assert listing_b.status_code == 200
            assert str(created_product_id) not in {item["id"] for item in listing_b.json()["data"]}

            own_detail = client.get(
                f"/api/v1/products/me/{created_product_id}", headers=headers_a
            )
            foreign_detail = client.get(
                f"/api/v1/products/me/{created_product_id}", headers=headers_b
            )
            assert own_detail.status_code == 200
            assert foreign_detail.status_code == 404

            forged_org = client.post(
                "/api/v1/products/me",
                headers=headers_a,
                json={
                    "organization_id": str(organization_b_id),
                    "category_id": str(category_id),
                    "product_name": "محاولة إسناد إلى مؤسسة أخرى",
                },
            )
            assert forged_org.status_code == 422
            assert client.get("/api/v1/products/me").status_code == 401
    finally:
        cleanup = SessionLocal()
        if created_product_id is not None:
            cleanup.query(Product).filter(Product.id == created_product_id).delete()
        cleanup.query(OrganizationUser).filter(
            OrganizationUser.id.in_([user_a_id, user_b_id])
        ).delete(synchronize_session=False)
        cleanup.query(Organization).filter(
            Organization.id.in_([organization_a_id, organization_b_id])
        ).delete(synchronize_session=False)
        cleanup.query(Category).filter(Category.id == category_id).delete()
        cleanup.commit()
        cleanup.close()
