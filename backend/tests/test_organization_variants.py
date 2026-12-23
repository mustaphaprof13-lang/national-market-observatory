import uuid

from fastapi.testclient import TestClient
from pwdlib import PasswordHash
from sqlalchemy.exc import IntegrityError

from app.api.routes.auth import create_access_token
from app.core.config import settings
from app.db.session import SessionLocal
from app.main import app
from app.models.catalog import Category, Product, ProductVariant
from app.models.organization import Organization
from app.models.organization_user import OrganizationUser


def test_organization_variant_management_is_tenant_scoped(monkeypatch):
    monkeypatch.setattr(settings, "secret_key", "test-secret-key-with-enough-entropy-for-variant-tests")
    db = SessionLocal()
    suffix = uuid.uuid4().hex[:10]
    category = Category(code=f"variant-{suffix}", name_ar="تصنيف نسخ المنتجات")
    org_a = Organization(legal_name=f"مصنع ألف {suffix}", organization_type="manufacturer",
                         country_code="DZ", status="approved")
    org_b = Organization(legal_name=f"مصنع باء {suffix}", organization_type="manufacturer",
                         country_code="DZ", status="approved")
    db.add_all([category, org_a, org_b])
    db.flush()
    hasher = PasswordHash.recommended()
    user_a = OrganizationUser(organization_id=org_a.id, email=f"va-{suffix}@example.dz",
        password_hash=hasher.hash("Test-Password-42!"), role="organization_admin", status="approved")
    user_b = OrganizationUser(organization_id=org_b.id, email=f"vb-{suffix}@example.dz",
        password_hash=hasher.hash("Test-Password-42!"), role="organization_admin", status="approved")
    product_a = Product(organization_id=org_a.id, category_id=category.id,
                        product_name="منتج ألف", status="published")
    product_b = Product(organization_id=org_b.id, category_id=category.id,
                        product_name="منتج باء", status="published")
    db.add_all([user_a, user_b, product_a, product_b])
    db.commit()
    ids = (category.id, org_a.id, org_b.id, user_a.id, user_b.id, product_a.id, product_b.id)
    token_a, token_b = create_access_token(user_a), create_access_token(user_b)
    db.close()
    variant_id = None
    try:
        with TestClient(app) as client:
            ha, hb = {"Authorization": f"Bearer {token_a}"}, {"Authorization": f"Bearer {token_b}"}
            payload = {"variant_name": "عبوة 500 مل", "sku": f"SKU-{suffix}",
                       "net_quantity": 500, "unit_code": "ml", "attributes": {"color": "clear"}}
            created = client.post(f"/api/v1/products/me/{ids[5]}/variants", headers=ha, json=payload)
            assert created.status_code == 201
            variant_id = uuid.UUID(created.json()["data"]["id"])
            assert created.json()["data"]["product_id"] == str(ids[5])
            duplicate = client.post(f"/api/v1/products/me/{ids[5]}/variants", headers=ha,
                json={**payload, "sku": f"  sku-{suffix.lower()}  "})
            assert duplicate.status_code == 409

            # Exercise the database constraint directly, bypassing API pre-checks.
            direct_duplicate = ProductVariant(
                # Deliberately claim another tenant: the DB trigger must derive
                # ownership from the product before the unique index is checked.
                product_id=ids[5], organization_id=ids[2],
                variant_name="نسخة مكررة عبر قاعدة البيانات",
                sku=f"  sku-{suffix.lower()}  ",
                attributes={},
            )
            direct_db = SessionLocal()
            direct_db.add(direct_duplicate)
            try:
                direct_db.commit()
                raise AssertionError("Database unique index accepted a normalized duplicate SKU")
            except IntegrityError:
                direct_db.rollback()
            finally:
                direct_db.close()

            other_org = client.post(f"/api/v1/products/me/{ids[6]}/variants", headers=hb,
                json={**payload, "sku": f"SKU-{suffix}"})
            assert other_org.status_code == 201
            assert client.get(f"/api/v1/products/me/{ids[5]}/variants", headers=ha).status_code == 200
            assert client.get(f"/api/v1/products/me/{ids[5]}/variants", headers=hb).status_code == 404
            assert client.patch(f"/api/v1/products/me/{ids[5]}/variants/{variant_id}",
                                headers=hb, json=payload).status_code == 404
            assert client.patch(f"/api/v1/products/me/{ids[6]}/variants/{variant_id}",
                                headers=ha, json=payload).status_code == 404
            changed = {**payload, "variant_name": "عبوة 750 مل", "net_quantity": 750}
            updated = client.patch(f"/api/v1/products/me/{ids[5]}/variants/{variant_id}",
                                   headers=ha, json=changed)
            assert updated.status_code == 200
            assert updated.json()["data"]["variant_name"] == "عبوة 750 مل"
            assert client.post(f"/api/v1/products/me/{ids[5]}/variants", headers=ha,
                               json={**payload, "organization_id": str(ids[2])}).status_code == 422
            assert client.get(f"/api/v1/products/me/{ids[5]}/variants").status_code == 401

            # Direct SQL cannot reassign a variant to a different tenant.
            ownership_db = SessionLocal()
            try:
                ownership_db.query(ProductVariant).filter(
                    ProductVariant.id == variant_id
                ).update({ProductVariant.organization_id: ids[2]}, synchronize_session=False)
                ownership_db.commit()
                protected_variant = ownership_db.query(ProductVariant).filter(
                    ProductVariant.id == variant_id
                ).one()
                assert protected_variant.organization_id == ids[1]
            finally:
                ownership_db.close()

            # Give the transferred variant a distinct SKU so the target
            # organization\'s existing SKU does not correctly block transfer.
            transfer_db = SessionLocal()
            try:
                transfer_db.query(ProductVariant).filter(
                    ProductVariant.id == variant_id
                ).update({ProductVariant.sku: f"TRANSFER-{suffix}"}, synchronize_session=False)
                transfer_db.commit()
            finally:
                transfer_db.close()

            # Directly transfer the parent product to another organization.
            # The DB trigger must propagate the new owner to its variants.
            transfer_db = SessionLocal()
            try:
                transfer_db.query(Product).filter(Product.id == ids[5]).update(
                    {Product.organization_id: ids[2]}, synchronize_session=False
                )
                transfer_db.commit()
                transferred_variant = transfer_db.query(ProductVariant).filter(
                    ProductVariant.id == variant_id
                ).one()
                assert transferred_variant.organization_id == ids[2]
            finally:
                transfer_db.close()
    finally:
        cleanup = SessionLocal()
        cleanup.query(ProductVariant).filter(ProductVariant.product_id.in_([ids[5], ids[6]])).delete(synchronize_session=False)
        cleanup.query(Product).filter(Product.id.in_([ids[5], ids[6]])).delete()
        cleanup.query(OrganizationUser).filter(OrganizationUser.id.in_([ids[3], ids[4]])).delete(synchronize_session=False)
        cleanup.query(Organization).filter(Organization.id.in_([ids[1], ids[2]])).delete()
        cleanup.query(Category).filter(Category.id == ids[0]).delete()
        cleanup.commit()
        cleanup.close()
