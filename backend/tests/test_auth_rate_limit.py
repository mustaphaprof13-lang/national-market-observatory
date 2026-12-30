from unittest.mock import AsyncMock

from fastapi import FastAPI
from fastapi.testclient import TestClient
from redis.asyncio import Redis
from redis.exceptions import ConnectionError as RedisConnectionError

from app.core.rate_limit import AuthRateLimitMiddleware


def _test_app(**middleware_options):
    test_app = FastAPI()
    test_app.add_middleware(AuthRateLimitMiddleware, limit=2, window_seconds=60, **middleware_options)

    @test_app.post("/api/v1/auth/login")
    def login():
        return {"ok": True}

    @test_app.post("/api/v1/auth/register")
    def register():
        return {"ok": True}

    @test_app.post("/api/v1/auth/verification/resend")
    def resend_verification():
        return {"ok": True}

    @test_app.post("/api/v1/auth/password-reset/request")
    def request_password_reset():
        return {"ok": True}

    @test_app.post("/api/v1/auth/password-reset/confirm")
    def confirm_password_reset():
        return {"ok": True}

    @test_app.post("/api/v1/organizations")
    def submit_organization():
        return {"ok": True}

    @test_app.post("/api/v1/batches/{batch_id}/evidence/me/upload")
    def upload_evidence(batch_id: str):
        return {"ok": True}

    @test_app.get("/api/v1/admin/one")
    def admin_read_one():
        return {"ok": True}

    @test_app.patch("/api/v1/admin/two")
    def admin_update_two():
        return {"ok": True}

    return test_app


def test_auth_endpoints_return_429_after_configured_limit():
    with TestClient(_test_app()) as client:
        first = client.post("/api/v1/auth/login")
        second = client.post("/api/v1/auth/login")
        third = client.post("/api/v1/auth/login")
        separate_path = client.post("/api/v1/auth/register")

    assert first.status_code == 200
    assert second.status_code == 200
    assert third.status_code == 429
    assert int(third.headers["Retry-After"]) >= 1
    assert separate_path.status_code == 200


def test_redis_backend_shares_limit_and_returns_429(monkeypatch):
    redis_client = AsyncMock()
    redis_client.eval.side_effect = [[1, 60], [2, 60], [3, 59]]
    monkeypatch.setattr(Redis, "from_url", lambda *args, **kwargs: redis_client)

    with TestClient(_test_app(redis_url="redis://localhost:6379/0")) as client:
        responses = [client.post("/api/v1/auth/login") for _ in range(3)]

    assert [response.status_code for response in responses] == [200, 200, 429]
    assert redis_client.eval.await_count == 3
    assert responses[2].headers["Retry-After"] == "59"


def test_redis_failure_fails_closed(monkeypatch):
    redis_client = AsyncMock()
    redis_client.eval.side_effect = RedisConnectionError("Redis unavailable")
    monkeypatch.setattr(Redis, "from_url", lambda *args, **kwargs: redis_client)

    with TestClient(_test_app(redis_url="redis://localhost:6379/0")) as client:
        response = client.post("/api/v1/auth/login")

    assert response.status_code == 503
    assert response.headers["Retry-After"] == "5"


def test_public_organization_submission_returns_429_after_configured_limit():
    with TestClient(_test_app()) as client:
        first = client.post("/api/v1/organizations")
        second = client.post("/api/v1/organizations")
        third = client.post("/api/v1/organizations")

    assert first.status_code == 200
    assert second.status_code == 200
    assert third.status_code == 429
    assert int(third.headers["Retry-After"]) >= 1


def test_evidence_upload_limit_is_shared_across_batch_ids():
    with TestClient(_test_app()) as client:
        first = client.post("/api/v1/batches/11111111-1111-4111-8111-111111111111/evidence/me/upload")
        second = client.post("/api/v1/batches/22222222-2222-4222-8222-222222222222/evidence/me/upload")
        third = client.post("/api/v1/batches/33333333-3333-4333-8333-333333333333/evidence/me/upload")

    assert first.status_code == 200
    assert second.status_code == 200
    assert third.status_code == 429
    assert int(third.headers["Retry-After"]) >= 1


def test_account_recovery_endpoints_return_429_after_configured_limit():
    paths = [
        "/api/v1/auth/verification/resend",
        "/api/v1/auth/password-reset/request",
        "/api/v1/auth/password-reset/confirm",
    ]
    with TestClient(_test_app()) as client:
        for path in paths:
            assert client.post(path).status_code == 200
            assert client.post(path).status_code == 200
            limited = client.post(path)
            assert limited.status_code == 429
            assert int(limited.headers["Retry-After"]) >= 1


# Import the production recovery router's request models directly. This catches
# import-time failures that endpoint middleware-only tests cannot detect.
from app.api.routes.account_recovery import PasswordResetRequest, RecoveryEmailRequest


def test_recovery_email_request_trims_and_normalizes_email():
    payload = RecoveryEmailRequest(email="  User@Example.COM  ")
    assert payload.email == "user@example.com"


def test_recovery_email_request_rejects_malformed_email():
    import pytest
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        RecoveryEmailRequest(email="not-an-email")


def test_recovery_email_request_rejects_extra_fields():
    import pytest
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        RecoveryEmailRequest(email="user@example.com", extra="unexpected")


def test_password_reset_request_rejects_short_password():
    import pytest
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        PasswordResetRequest(token="t" * 40, new_password="short")


def test_password_reset_request_rejects_short_token():
    import pytest
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        PasswordResetRequest(token="too-short", new_password="a-secure-password")


def test_password_reset_request_rejects_extra_fields():
    import pytest
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        PasswordResetRequest(
            token="t" * 40,
            new_password="a-secure-password",
            admin_override=True,
        )


def test_password_reset_request_accepts_valid_token_and_password():
    payload = PasswordResetRequest(token="t" * 40, new_password="a-secure-password")
    assert payload.token == "t" * 40
    assert payload.new_password == "a-secure-password"


from unittest.mock import MagicMock

from app.api.routes.account_recovery import revoke_token


def test_revoke_token_marks_token_used_and_commits():
    import hashlib

    db = MagicMock()
    raw = "raw-recovery-token"

    revoke_token(db, raw)

    db.execute.assert_called_once()
    statement = db.execute.call_args.args[0]
    assert "auth_action_tokens.token_hash" in str(statement)
    assert "auth_action_tokens.used_at" in str(statement)
    assert hashlib.sha256(raw.encode()).hexdigest() in statement.compile().params.values()
    db.commit.assert_called_once()


from types import SimpleNamespace

from app.api.routes import account_recovery


def test_deliver_verification_email_uses_configured_base_url(monkeypatch):
    sent = []
    monkeypatch.setattr(account_recovery.settings, "account_action_base_url", "https://observatory.example/actions/")
    monkeypatch.setattr(account_recovery, "send_account_email", lambda *args: sent.append(args))

    account_recovery.deliver_token(SimpleNamespace(email="user@example.com"), "raw-token", "email_verification")

    recipient, subject, body = sent[0]
    assert recipient == "user@example.com"
    assert "تأكيد البريد الإلكتروني" in subject
    assert "https://observatory.example/actions/verify-email?token=raw-token" in body
    assert "24 ساعة" in body


def test_deliver_password_reset_email_uses_reset_route(monkeypatch):
    sent = []
    monkeypatch.setattr(account_recovery.settings, "account_action_base_url", "https://observatory.example")
    monkeypatch.setattr(account_recovery, "send_account_email", lambda *args: sent.append(args))

    account_recovery.deliver_token(SimpleNamespace(email="user@example.com"), "raw-token", "password_reset")

    recipient, subject, body = sent[0]
    assert recipient == "user@example.com"
    assert "استعادة كلمة المرور" in subject
    assert "https://observatory.example/reset-password?token=raw-token" in body
    assert "30 دقيقة" in body


import pytest
from fastapi import HTTPException


@pytest.mark.parametrize(
    "endpoint,purpose,payload",
    [
        (account_recovery.resend_verification, "email_verification", RecoveryEmailRequest(email="user@example.com")),
        (account_recovery.request_password_reset, "password_reset", RecoveryEmailRequest(email="user@example.com")),
    ],
)
def test_failed_recovery_email_revokes_issued_token(monkeypatch, endpoint, purpose, payload):
    db = MagicMock()
    user = SimpleNamespace(id="user-id", email="user@example.com", email_verified=False)
    db.scalar.return_value = user
    revoke_calls = []
    monkeypatch.setattr(account_recovery, "issue_token", lambda *args: "raw-token")
    monkeypatch.setattr(account_recovery, "deliver_token", lambda *args: (_ for _ in ()).throw(RuntimeError("SMTP failed")))
    monkeypatch.setattr(account_recovery, "revoke_token", lambda session, raw: revoke_calls.append((session, raw)))

    result = endpoint(payload, db)
    assert result["success"] is True
    assert result["message"]

    # The SMTP failure for a known address must not reveal account existence.
    db.scalar.return_value = None
    unknown_result = endpoint(payload, db)
    assert unknown_result == result

    assert revoke_calls == [(db, "raw-token")]
    db.commit.assert_called_once()

from types import SimpleNamespace


def test_password_reset_invalidates_all_unused_action_tokens(monkeypatch):
    db = MagicMock()
    record = SimpleNamespace(user_id="user-id")
    user = SimpleNamespace(id="user-id", password_hash="old-hash", token_version=4)
    db.get.return_value = user
    db.scalar.side_effect = ["user-id", user]
    monkeypatch.setattr(account_recovery, "consume_token", lambda *args: record)
    monkeypatch.setattr(account_recovery.password_hasher, "hash", lambda password: "new-hash")

    result = account_recovery.confirm_password_reset(
        PasswordResetRequest(token="t" * 40, new_password="a-secure-password"), db
    )

    assert result["success"] is True
    assert user.password_hash == "new-hash"
    assert user.token_version == 5
    assert db.execute.call_count == 1
    statement = db.execute.call_args.args[0]
    assert "auth_action_tokens.user_id" in str(statement)
    assert "auth_action_tokens.used_at" in str(statement)
    db.commit.assert_called_once()


from app.api.routes import auth as auth_routes
from app.api.routes.auth import AccountRegistration
from uuid import UUID


def test_registration_failed_verification_email_revokes_token(monkeypatch):
    db = MagicMock()
    organization = SimpleNamespace(id=UUID("00000000-0000-0000-0000-000000000001"))
    db.scalar.side_effect = [organization, None]
    issued = []
    revoked = []

    monkeypatch.setattr(auth_routes.password_hasher, "hash", lambda password: "hashed-password")
    monkeypatch.setattr(auth_routes, "issue_token", lambda *args: "raw-verification-token")
    monkeypatch.setattr(auth_routes, "deliver_token", lambda *args: (_ for _ in ()).throw(RuntimeError("SMTP failed")))
    monkeypatch.setattr(auth_routes, "revoke_token", lambda session, raw: revoked.append((session, raw)))

    payload = AccountRegistration(
        organization_id=organization.id,
        email="new-user@example.com",
        password="a-secure-password",
    )

    with pytest.raises(HTTPException) as exc:
        auth_routes.register_account(payload, db)

    assert exc.value.status_code == 503
    assert revoked == [(db, "raw-verification-token")]
    db.commit.assert_called_once()



def test_admin_key_attempts_share_a_limit_across_routes_and_methods():
    headers = {"X-Admin-Key": "incorrect-or-correct-key"}
    with TestClient(_test_app(admin_limit=2)) as client:
        first = client.get("/api/v1/admin/one", headers=headers)
        second = client.patch("/api/v1/admin/two", headers=headers)
        third = client.get("/api/v1/admin/one", headers=headers)
        no_key = client.get("/api/v1/admin/one")

    assert first.status_code == 200
    assert second.status_code == 200
    assert third.status_code == 429
    assert int(third.headers["Retry-After"]) >= 1
    assert no_key.status_code == 200


def test_redis_admin_key_attempts_share_a_global_bucket(monkeypatch):
    redis_client = AsyncMock()
    redis_client.eval.side_effect = [[1, 60], [2, 60], [3, 59]]
    monkeypatch.setattr(Redis, "from_url", lambda *args, **kwargs: redis_client)
    headers = {"X-Admin-Key": "wrong-key"}

    with TestClient(_test_app(admin_limit=2, redis_url="redis://localhost:6379/0")) as client:
        first = client.get("/api/v1/admin/one", headers=headers)
        second = client.patch("/api/v1/admin/two", headers=headers)
        third = client.get("/api/v1/admin/one", headers=headers)

    assert [first.status_code, second.status_code, third.status_code] == [200, 200, 429]
    assert redis_client.eval.await_count == 3
    assert third.headers["Retry-After"] == "59"



def test_forwarded_for_header_cannot_change_rate_limit_identity():
    # The middleware deliberately keys limits from the ASGI peer address,
    # not from a caller-controlled X-Forwarded-For header.
    with TestClient(_test_app(), client=("198.51.100.10", 12345)) as client:
        first = client.post(
            "/api/v1/auth/login",
            headers={"X-Forwarded-For": "203.0.113.1"},
        )
        second = client.post(
            "/api/v1/auth/login",
            headers={"X-Forwarded-For": "203.0.113.2"},
        )
        third = client.post(
            "/api/v1/auth/login",
            headers={"X-Forwarded-For": "203.0.113.3"},
        )

    assert first.status_code == 200
    assert second.status_code == 200
    assert third.status_code == 429


def test_distinct_peer_ips_have_independent_rate_limit_buckets():
    # Both clients must share the same app/middleware instance so the test
    # verifies IP partitioning rather than separate in-memory limiter state.
    app = _test_app()
    with (
        TestClient(app, client=("198.51.100.10", 12345)) as first_client,
        TestClient(app, client=("198.51.100.20", 12345)) as second_client,
    ):
        first = first_client.post("/api/v1/auth/login")
        second = first_client.post("/api/v1/auth/login")
        limited = first_client.post("/api/v1/auth/login")
        other_ip = second_client.post("/api/v1/auth/login")

    assert first.status_code == 200
    assert second.status_code == 200
    assert limited.status_code == 429
    assert other_ip.status_code == 200


def test_redis_rate_limit_keys_use_peer_ip_and_ignore_forwarded_for(monkeypatch):
    redis_client = AsyncMock()
    redis_client.eval.side_effect = [[1, 60], [2, 60], [3, 59], [1, 60]]
    monkeypatch.setattr(Redis, "from_url", lambda *args, **kwargs: redis_client)
    app = _test_app(redis_url="redis://localhost:6379/0")

    with (
        TestClient(app, client=("198.51.100.10", 12345)) as first_client,
        TestClient(app, client=("198.51.100.20", 12345)) as second_client,
    ):
        first = first_client.post(
            "/api/v1/auth/login",
            headers={"X-Forwarded-For": "203.0.113.1"},
        )
        second = first_client.post(
            "/api/v1/auth/login",
            headers={"X-Forwarded-For": "203.0.113.2"},
        )
        limited = first_client.post(
            "/api/v1/auth/login",
            headers={"X-Forwarded-For": "203.0.113.3"},
        )
        other_ip = second_client.post(
            "/api/v1/auth/login",
            headers={"X-Forwarded-For": "203.0.113.1"},
        )

    assert [first.status_code, second.status_code, limited.status_code, other_ip.status_code] == [
        200, 200, 429, 200
    ]
    redis_keys = [call.args[2] for call in redis_client.eval.await_args_list]
    assert redis_keys[0] == redis_keys[1] == redis_keys[2]
    assert redis_keys[3] != redis_keys[0]
