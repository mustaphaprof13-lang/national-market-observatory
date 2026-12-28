import uuid

from fastapi.testclient import TestClient

from app.core.config import settings
from app.db.session import SessionLocal
from app.main import app
from app.models.account_audit import AccountAuditLog
from app.models.organization import Organization
from app.models.organization_user import OrganizationUser


def test_account_review_audit_survives_account_deletion(monkeypatch):
    monkeypatch.setattr(settings, "admin_api_key", "test-admin-secret")
    db = SessionLocal()
    organization = Organization(
        legal_name=f"مؤسسة حفظ التدقيق {uuid.uuid4().hex[:10]}",
        organization_type="manufacturer",
        country_code="DZ",
        status="approved",
    )
    db.add(organization)
    db.flush()
    user = OrganizationUser(
        organization_id=organization.id,
        email=f"audit-retain-{uuid.uuid4().hex[:8]}@example.dz",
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
            reviewed = client.patch(
                f"/api/v1/auth/admin/{user_id}/review",
                headers={"X-Admin-Key": "test-admin-secret"},
                json={"status": "approved"},
            )
            assert reviewed.status_code == 200

        cleanup_user = SessionLocal()
        cleanup_user.query(OrganizationUser).filter(OrganizationUser.id == user_id).delete()
        cleanup_user.commit()
        cleanup_user.close()

        audit_db = SessionLocal()
        record = audit_db.query(AccountAuditLog).filter(AccountAuditLog.account_id == user_id).one()
        assert record.previous_status == "pending"
        assert record.new_status == "approved"
        audit_db.close()
    finally:
        cleanup = SessionLocal()
        cleanup.query(AccountAuditLog).filter(AccountAuditLog.account_id == user_id).delete()
        cleanup.query(OrganizationUser).filter(OrganizationUser.id == user_id).delete()
        cleanup.query(Organization).filter(Organization.id == organization_id).delete()
        cleanup.commit()
        cleanup.close()
