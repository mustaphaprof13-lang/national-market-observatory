import uuid
from datetime import timedelta

from fastapi.testclient import TestClient
from pwdlib import PasswordHash

from app.api.routes.account_recovery import issue_token
from app.db.session import SessionLocal
from app.main import app
from app.models.auth_token import AuthActionToken
from app.models.organization import Organization
from app.models.organization_user import OrganizationUser

password_hasher = PasswordHash.recommended()


def create_test_account():
    db = SessionLocal()
    organization = Organization(
        legal_name=f"مؤسسة استعادة اختبار {uuid.uuid4().hex[:10]}",
        organization_type="manufacturer",
        country_code="DZ",
        status="approved",
    )
    db.add(organization)
    db.flush()
    user = OrganizationUser(
        organization_id=organization.id,
        email=f"recovery-{uuid.uuid4().hex[:10]}@example.dz",
        password_hash=password_hasher.hash("Old-Password-123!"),
        status="pending",
        email_verified=False,
    )
    db.add(user)
    db.commit()
    ids = (organization.id, user.id, user.email)
    db.close()
    return ids


def cleanup_account(organization_id, user_id):
    db = SessionLocal()
    db.query(AuthActionToken).filter(AuthActionToken.user_id == user_id).delete()
    db.query(OrganizationUser).filter(OrganizationUser.id == user_id).delete()
    db.query(Organization).filter(Organization.id == organization_id).delete()
    db.commit()
    db.close()


def test_email_verification_token_is_single_use_and_only_hash_is_stored():
    organization_id, user_id, email = create_test_account()
    db = SessionLocal()
    raw_token = issue_token(db, db.get(OrganizationUser, user_id), "email_verification", timedelta(hours=24))
    db.commit()
    stored = db.query(AuthActionToken).filter(AuthActionToken.user_id == user_id).one()
    assert stored.token_hash != raw_token
    db.close()

    try:
        with TestClient(app) as client:
            verified = client.get("/api/v1/auth/verify-email", params={"token": raw_token})
            assert verified.status_code == 200
            assert verified.json()["success"] is True
            reused = client.get("/api/v1/auth/verify-email", params={"token": raw_token})
            assert reused.status_code == 400

        db = SessionLocal()
        assert db.get(OrganizationUser, user_id).email_verified is True
        assert db.query(AuthActionToken).filter(AuthActionToken.user_id == user_id).one().used_at is not None
        db.close()
    finally:
        cleanup_account(organization_id, user_id)


def test_password_reset_changes_password_and_consumes_token():
    organization_id, user_id, email = create_test_account()
    db = SessionLocal()
    raw_token = issue_token(db, db.get(OrganizationUser, user_id), "password_reset", timedelta(minutes=30))
    db.commit()
    db.close()

    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/v1/auth/password-reset/confirm",
                json={"token": raw_token, "new_password": "New-Strong-Password-77!"},
            )
            assert response.status_code == 200
            assert response.json()["success"] is True
            reused = client.post(
                "/api/v1/auth/password-reset/confirm",
                json={"token": raw_token, "new_password": "Another-Strong-Password-88!"},
            )
            assert reused.status_code == 400

        db = SessionLocal()
        saved_user = db.get(OrganizationUser, user_id)
        assert password_hasher.verify("New-Strong-Password-77!", saved_user.password_hash)
        assert not password_hasher.verify("Old-Password-123!", saved_user.password_hash)
        db.close()
    finally:
        cleanup_account(organization_id, user_id)
