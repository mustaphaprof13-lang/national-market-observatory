import uuid

from fastapi.testclient import TestClient

from app.core.config import settings
from app.db.session import SessionLocal
from app.main import app
from app.models.organization import Organization
from app.models.organization_user import OrganizationUser


def test_organization_account_requires_admin_approval_and_uses_bearer_token(monkeypatch):
    from app.api.routes import auth as auth_routes
    monkeypatch.setattr(auth_routes, 'deliver_token', lambda user, token, purpose: None)
    monkeypatch.setattr(settings, "admin_api_key", "test-admin-secret")
    monkeypatch.setattr(settings, "secret_key", "test-secret-key-with-enough-entropy-for-auth-tests")
    db = SessionLocal()
    organization = Organization(
        legal_name=f"مؤسسة حسابات اختبار {uuid.uuid4().hex[:10]}",
        organization_type="manufacturer",
        country_code="DZ",
        status="approved",
    )
    db.add(organization)
    db.commit()
    organization_id = organization.id
    db.close()

    user_id = None
    try:
        with TestClient(app) as client:
            registration = client.post(
                "/api/v1/auth/register",
                json={
                    "organization_id": str(organization_id),
                    "email": f"TEST-{uuid.uuid4().hex[:8]}@example.dz",
                    "password": "Correct-Horse-42!",
                },
            )
            assert registration.status_code == 201
            assert registration.json()["data"]["status"] == "pending"
            user_id = uuid.UUID(registration.json()["data"]["id"])

            pending_login = client.post(
                "/api/v1/auth/login",
                json={"email": registration.json()["data"]["email"], "password": "Correct-Horse-42!"},
            )
            assert pending_login.status_code == 403

            pending = client.get(
                "/api/v1/auth/admin/pending",
                headers={"X-Admin-Key": "test-admin-secret"},
            )
            assert pending.status_code == 200
            assert any(item["id"] == str(user_id) for item in pending.json()["data"])

            approved = client.patch(
                f"/api/v1/auth/admin/{user_id}/review",
                headers={"X-Admin-Key": "test-admin-secret"},
                json={"status": "approved"},
            )
            assert approved.status_code == 200
            db = SessionLocal()
            verified_user = db.get(OrganizationUser, user_id)
            verified_user.email_verified = True
            db.commit()
            db.close()
            login = client.post(
                "/api/v1/auth/login",
                json={"email": registration.json()["data"]["email"], "password": "Correct-Horse-42!"},
            )
            assert login.status_code == 200
            token = login.json()["access_token"]
            profile = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
            assert profile.status_code == 200
            assert profile.json()["data"]["organization_id"] == str(organization_id)
            assert profile.json()["data"]["role"] == "organization_admin"
            assert client.get("/api/v1/auth/me").status_code == 401

            db = SessionLocal()
            organization_record = db.get(Organization, organization_id)
            organization_record.status = "rejected"
            db.commit()
            db.close()
            disabled_org_profile = client.get(
                "/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}
            )
            assert disabled_org_profile.status_code == 401

        db = SessionLocal()
        saved_user = db.get(OrganizationUser, user_id)
        assert saved_user is not None
        assert saved_user.password_hash != "Correct-Horse-42!"
        assert saved_user.password_hash.startswith("$argon2")
        db.close()
    finally:
        cleanup = SessionLocal()
        if user_id is not None:
            cleanup.query(OrganizationUser).filter(OrganizationUser.id == user_id).delete()
        cleanup.query(Organization).filter(Organization.id == organization_id).delete()
        cleanup.commit()
        cleanup.close()


def test_organization_account_registration_rejects_short_password():
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/auth/register",
            json={
                "organization_id": str(uuid.uuid4()),
                "email": "weak@example.dz",
                "password": "short",
            },
        )
    assert response.status_code == 422



def test_concurrent_duplicate_account_registration_returns_generic_failure(monkeypatch):
    from sqlalchemy.exc import IntegrityError
    from app.api.routes import auth as auth_routes

    monkeypatch.setattr(auth_routes, "deliver_token", lambda user, token, purpose: None)
    setup = SessionLocal()
    organization = Organization(
        legal_name=f"مؤسسة سباق التسجيل {uuid.uuid4().hex[:10]}",
        organization_type="manufacturer",
        country_code="DZ",
        status="approved",
    )
    setup.add(organization)
    setup.commit()
    organization_id = organization.id
    setup.close()
    db = SessionLocal()

    def fail_flush():
        raise IntegrityError("INSERT organization_users", {}, Exception("unique email violation"))

    def override_db():
        try:
            db.flush = fail_flush
            yield db
        finally:
            db.close()

    app.dependency_overrides[auth_routes.get_db] = override_db
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/v1/auth/register",
                json={
                    "organization_id": str(organization_id),
                    "email": f"race-{uuid.uuid4().hex[:8]}@example.dz",
                    "password": "Correct-Horse-42!",
                },
            )
        assert response.status_code == 400
        assert response.json()["detail"] == "تعذر إتمام التسجيل؛ تحقق من البيانات أو استخدم مسار استعادة الحساب إذا كان لديك حساب سابق"
    finally:
        app.dependency_overrides.pop(auth_routes.get_db, None)
        cleanup = SessionLocal()
        cleanup.query(Organization).filter(Organization.id == organization_id).delete()
        cleanup.commit()
        cleanup.close()



def test_admin_account_review_writes_audit_record(monkeypatch):
    from app.core.config import settings
    from app.models.account_audit import AccountAuditLog

    monkeypatch.setattr(settings, "admin_api_key", "test-admin-secret")
    db = SessionLocal()
    organization = Organization(
        legal_name=f"مؤسسة سجل تدقيق {uuid.uuid4().hex[:10]}",
        organization_type="manufacturer",
        country_code="DZ",
        status="approved",
    )
    db.add(organization)
    db.flush()
    user = OrganizationUser(
        organization_id=organization.id,
        email=f"audit-{uuid.uuid4().hex[:8]}@example.dz",
        password_hash="test-hash",
        role="organization_admin",
        status="pending",
    )
    db.add(user)
    db.commit()
    organization_id, user_id = organization.id, user.id
    db.close()
    try:
        with TestClient(app) as client:
            response = client.patch(
                f"/api/v1/auth/admin/{user_id}/review",
                headers={"X-Admin-Key": "test-admin-secret"},
                json={"status": "approved"},
            )
            assert response.status_code == 200
            audit = client.get(
                "/api/v1/auth/admin/audit",
                headers={"X-Admin-Key": "test-admin-secret"},
            )
            assert audit.status_code == 200
            record = next(item for item in audit.json()["data"] if item["account_id"] == str(user_id))
            assert record["previous_status"] == "pending"
            assert record["new_status"] == "approved"
            assert record["action"] == "account_review"
    finally:
        cleanup = SessionLocal()
        cleanup.query(AccountAuditLog).filter(AccountAuditLog.account_id == user_id).delete()
        cleanup.query(OrganizationUser).filter(OrganizationUser.id == user_id).delete()
        cleanup.query(Organization).filter(Organization.id == organization_id).delete()
        cleanup.commit()
        cleanup.close()
