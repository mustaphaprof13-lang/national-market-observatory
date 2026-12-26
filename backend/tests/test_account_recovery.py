import uuid
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from pwdlib import PasswordHash

from app.api.routes.account_recovery import deliver_token, issue_token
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



def test_registration_issues_and_delivers_email_verification(monkeypatch):
    organization_id, user_id, email = create_test_account()
    db = SessionLocal()
    db.query(OrganizationUser).filter(OrganizationUser.id == user_id).delete()
    db.commit()
    db.close()
    delivered = []
    monkeypatch.setattr(
        "app.api.routes.account_recovery.send_account_email",
        lambda recipient, subject, body: delivered.append((recipient, subject, body)),
    )

    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/v1/auth/register",
                json={
                    "organization_id": str(organization_id),
                    "email": email,
                    "password": "Registration-Strong-123!",
                },
            )
            assert response.status_code == 201
            assert response.json()["success"] is True
        assert delivered and delivered[0][0] == email
        assert "verify-email?token=" in delivered[0][2]
        db = SessionLocal()
        registered = db.query(OrganizationUser).filter(OrganizationUser.email == email).one()
        token = db.query(AuthActionToken).filter(
            AuthActionToken.user_id == registered.id,
            AuthActionToken.purpose == "email_verification",
        ).one()
        assert registered.email_verified is False
        assert token.token_hash not in delivered[0][2]
        db.close()
    finally:
        db = SessionLocal()
        registered = db.query(OrganizationUser).filter(OrganizationUser.email == email).first()
        if registered:
            db.query(AuthActionToken).filter(AuthActionToken.user_id == registered.id).delete()
            db.delete(registered)
        db.query(Organization).filter(Organization.id == organization_id).delete()
        db.commit()
        db.close()


def test_login_requires_verified_email_and_approved_organization():
    organization_id, user_id, email = create_test_account()
    db = SessionLocal()
    user = db.get(OrganizationUser, user_id)
    user.status = "approved"
    user.email_verified = False
    db.commit()
    db.close()

    try:
        with TestClient(app) as client:
            denied = client.post(
                "/api/v1/auth/login",
                json={"email": email, "password": "Old-Password-123!"},
            )
            assert denied.status_code == 403
            assert "تأكيد البريد" in denied.json()["detail"]

            db = SessionLocal()
            db.get(OrganizationUser, user_id).email_verified = True
            db.commit()
            db.close()
            allowed = client.post(
                "/api/v1/auth/login",
                json={"email": email, "password": "Old-Password-123!"},
            )
            assert allowed.status_code == 200
            assert allowed.json()["access_token"]
    finally:
        cleanup_account(organization_id, user_id)



def test_account_action_emails_link_to_frontend_routes(monkeypatch):
    from types import SimpleNamespace
    from app.core.config import settings
    from app.api.routes import account_recovery

    delivered = []
    monkeypatch.setattr(settings, "account_action_base_url", "https://portal.example.dz")
    monkeypatch.setattr(
        account_recovery,
        "send_account_email",
        lambda recipient, subject, body: delivered.append(body),
    )
    user = SimpleNamespace(email="portal@example.dz")

    deliver_token(user, "verify-token", "email_verification")
    deliver_token(user, "reset-token", "password_reset")

    assert "https://portal.example.dz/verify-email?token=verify-token" in delivered[0]
    assert "https://portal.example.dz/reset-password?token=reset-token" in delivered[1]


def test_password_reset_revokes_existing_bearer_tokens_immediately():
    from app.api.routes.auth import create_access_token

    organization_id, user_id, email = create_test_account()
    db = SessionLocal()
    user = db.get(OrganizationUser, user_id)
    user.status = "approved"
    user.email_verified = True
    old_access_token = create_access_token(user)
    raw_reset_token = issue_token(db, user, "password_reset", timedelta(minutes=30))
    db.commit()
    db.close()

    try:
        with TestClient(app) as client:
            headers = {"Authorization": f"Bearer {old_access_token}"}
            assert client.get("/api/v1/auth/me", headers=headers).status_code == 200

            reset = client.post(
                "/api/v1/auth/password-reset/confirm",
                json={"token": raw_reset_token, "new_password": "New-Password-After-Reset-99!"},
            )
            assert reset.status_code == 200
            assert client.get("/api/v1/auth/me", headers=headers).status_code == 401

            login = client.post(
                "/api/v1/auth/login",
                json={"email": email, "password": "New-Password-After-Reset-99!"},
            )
            assert login.status_code == 200
            new_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
            assert client.get("/api/v1/auth/me", headers=new_headers).status_code == 200
    finally:
        cleanup_account(organization_id, user_id)


def test_expired_email_verification_token_is_rejected():
    from datetime import datetime, timezone

    organization_id, user_id, email = create_test_account()
    db = SessionLocal()
    raw_token = issue_token(db, db.get(OrganizationUser, user_id), "email_verification", timedelta(hours=24))
    db.commit()
    token_record = db.query(AuthActionToken).filter(AuthActionToken.user_id == user_id).one()
    token_record.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.commit()
    db.close()

    try:
        with TestClient(app) as client:
            response = client.get("/api/v1/auth/verify-email", params={"token": raw_token})
            assert response.status_code == 400

        db = SessionLocal()
        assert db.get(OrganizationUser, user_id).email_verified is False
        db.close()
    finally:
        cleanup_account(organization_id, user_id)



def test_email_verification_token_cannot_be_used_for_password_reset():
    organization_id, user_id, email = create_test_account()
    db = SessionLocal()
    raw_token = issue_token(
        db,
        db.get(OrganizationUser, user_id),
        "email_verification",
        timedelta(hours=24),
    )
    db.commit()
    db.close()

    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/v1/auth/password-reset/confirm",
                json={"token": raw_token, "new_password": "Wrong-Purpose-Password-99!"},
            )
            assert response.status_code == 400

        db = SessionLocal()
        saved_user = db.get(OrganizationUser, user_id)
        assert password_hasher.verify("Old-Password-123!", saved_user.password_hash)
        assert saved_user.email_verified is False
        token_record = db.query(AuthActionToken).filter(AuthActionToken.user_id == user_id).one()
        assert token_record.used_at is None
        db.close()
    finally:
        cleanup_account(organization_id, user_id)



def test_resend_verification_does_not_issue_token_for_already_verified_account(monkeypatch):
    organization_id, user_id, email = create_test_account()
    db = SessionLocal()
    user = db.get(OrganizationUser, user_id)
    user.email_verified = True
    db.commit()
    db.close()
    delivered = []
    monkeypatch.setattr(
        "app.api.routes.account_recovery.send_account_email",
        lambda recipient, subject, body: delivered.append((recipient, subject, body)),
    )

    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/v1/auth/verification/resend",
                json={"email": email},
            )
            assert response.status_code == 200
            assert response.json()["success"] is True

        db = SessionLocal()
        assert db.query(AuthActionToken).filter(AuthActionToken.user_id == user_id).count() == 0
        assert delivered == []
        assert db.get(OrganizationUser, user_id).email_verified is True
        db.close()
    finally:
        cleanup_account(organization_id, user_id)



def test_resend_verification_delivers_fresh_token_to_unverified_account(monkeypatch):
    organization_id, user_id, email = create_test_account()
    delivered = []
    monkeypatch.setattr(
        "app.api.routes.account_recovery.send_account_email",
        lambda recipient, subject, body: delivered.append((recipient, subject, body)),
    )

    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/v1/auth/verification/resend",
                json={"email": email},
            )
            assert response.status_code == 200
            assert response.json()["success"] is True

        db = SessionLocal()
        saved_user = db.get(OrganizationUser, user_id)
        token = db.query(AuthActionToken).filter(
            AuthActionToken.user_id == user_id,
            AuthActionToken.purpose == "email_verification",
        ).one()
        assert saved_user.email_verified is False
        assert token.used_at is None
        assert token.expires_at > datetime.now(timezone.utc)
        assert len(delivered) == 1
        assert delivered[0][0] == email
        assert "verify-email?token=" in delivered[0][2]
        assert token.token_hash not in delivered[0][2]
        db.close()
    finally:
        cleanup_account(organization_id, user_id)



def test_resend_verification_invalidates_previous_unused_link(monkeypatch):
    organization_id, user_id, email = create_test_account()
    db = SessionLocal()
    old_token = issue_token(db, db.get(OrganizationUser, user_id), "email_verification", timedelta(hours=24))
    db.commit()
    db.close()
    delivered = []
    monkeypatch.setattr(
        "app.api.routes.account_recovery.send_account_email",
        lambda recipient, subject, body: delivered.append(body),
    )

    try:
        with TestClient(app) as client:
            response = client.post("/api/v1/auth/verification/resend", json={"email": email})
            assert response.status_code == 200
            assert client.get("/api/v1/auth/verify-email", params={"token": old_token}).status_code == 400
            new_token = delivered[0].split("verify-email?token=", 1)[1].split()[0]
            verified = client.get("/api/v1/auth/verify-email", params={"token": new_token})
            assert verified.status_code == 200

        db = SessionLocal()
        tokens = db.query(AuthActionToken).filter(
            AuthActionToken.user_id == user_id,
            AuthActionToken.purpose == "email_verification",
        ).all()
        assert len(tokens) == 2
        assert all(token.used_at is not None for token in tokens)
        assert db.get(OrganizationUser, user_id).email_verified is True
        db.close()
    finally:
        cleanup_account(organization_id, user_id)



def test_resend_verification_preserves_password_reset_tokens(monkeypatch):
    organization_id, user_id, email = create_test_account()
    db = SessionLocal()
    user = db.get(OrganizationUser, user_id)
    verification_token = issue_token(db, user, "email_verification", timedelta(hours=24))
    password_reset_token = issue_token(db, user, "password_reset", timedelta(minutes=30))
    db.commit()
    db.close()
    monkeypatch.setattr(
        "app.api.routes.account_recovery.send_account_email",
        lambda recipient, subject, body: None,
    )

    try:
        with TestClient(app) as client:
            response = client.post("/api/v1/auth/verification/resend", json={"email": email})
            assert response.status_code == 200

        db = SessionLocal()
        verification = db.query(AuthActionToken).filter(
            AuthActionToken.user_id == user_id,
            AuthActionToken.token_hash == __import__("hashlib").sha256(verification_token.encode()).hexdigest(),
        ).one()
        reset = db.query(AuthActionToken).filter(
            AuthActionToken.user_id == user_id,
            AuthActionToken.token_hash == __import__("hashlib").sha256(password_reset_token.encode()).hexdigest(),
        ).one()
        assert verification.used_at is not None
        assert reset.used_at is None
        assert reset.purpose == "password_reset"
        db.close()
    finally:
        cleanup_account(organization_id, user_id)



def test_password_reset_request_does_not_disclose_account_existence(monkeypatch):
    organization_id, user_id, email = create_test_account()
    delivered = []
    monkeypatch.setattr(
        "app.api.routes.account_recovery.deliver_token",
        lambda user, raw, purpose: delivered.append((user.email, purpose)),
    )
    unknown_email = f"missing-{uuid.uuid4().hex[:10]}@example.dz"

    try:
        with TestClient(app) as client:
            known = client.post("/api/v1/auth/password-reset/request", json={"email": email})
            unknown = client.post("/api/v1/auth/password-reset/request", json={"email": unknown_email})

        assert known.status_code == unknown.status_code == 200
        assert known.json() == unknown.json()
        assert delivered == [(email, "password_reset")]

        db = SessionLocal()
        issued = db.query(AuthActionToken).filter(
            AuthActionToken.user_id == user_id,
            AuthActionToken.purpose == "password_reset",
        ).all()
        assert len(issued) == 1
        assert issued[0].used_at is None
        db.close()
    finally:
        cleanup_account(organization_id, user_id)


def test_password_reset_request_smtp_failure_does_not_disclose_account(monkeypatch):
    organization_id, user_id, email = create_test_account()
    monkeypatch.setattr(
        "app.api.routes.account_recovery.deliver_token",
        lambda user, raw, purpose: (_ for _ in ()).throw(RuntimeError("SMTP unavailable")),
    )
    unknown_email = f"missing-{uuid.uuid4().hex[:10]}@example.dz"

    try:
        with TestClient(app) as client:
            known = client.post("/api/v1/auth/password-reset/request", json={"email": email})
            unknown = client.post("/api/v1/auth/password-reset/request", json={"email": unknown_email})

        assert known.status_code == unknown.status_code == 200
        assert known.json() == unknown.json()

        db = SessionLocal()
        tokens = db.query(AuthActionToken).filter(
            AuthActionToken.user_id == user_id,
            AuthActionToken.purpose == "password_reset",
        ).all()
        assert len(tokens) == 1
        assert tokens[0].used_at is not None
        db.close()
    finally:
        cleanup_account(organization_id, user_id)



def test_password_reset_request_invalidates_previous_unused_link(monkeypatch):
    organization_id, user_id, email = create_test_account()
    db = SessionLocal()
    old_token = issue_token(db, db.get(OrganizationUser, user_id), "password_reset", timedelta(minutes=30))
    db.commit()
    db.close()
    delivered = []
    monkeypatch.setattr(
        "app.api.routes.account_recovery.deliver_token",
        lambda user, raw, purpose: delivered.append(raw),
    )

    try:
        with TestClient(app) as client:
            response = client.post("/api/v1/auth/password-reset/request", json={"email": email})
            assert response.status_code == 200
            assert len(delivered) == 1
            old_attempt = client.post(
                "/api/v1/auth/password-reset/confirm",
                json={"token": old_token, "new_password": "Old-Link-Password-99!"},
            )
            assert old_attempt.status_code == 400
            new_attempt = client.post(
                "/api/v1/auth/password-reset/confirm",
                json={"token": delivered[0], "new_password": "New-Link-Password-99!"},
            )
            assert new_attempt.status_code == 200
    finally:
        cleanup_account(organization_id, user_id)
