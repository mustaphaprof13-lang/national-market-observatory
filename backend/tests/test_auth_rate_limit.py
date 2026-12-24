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
\n\ndef test_account_recovery_endpoints_return_429_after_configured_limit():\n    paths = [\n        "/api/v1/auth/verification/resend",\n        "/api/v1/auth/password-reset/request",\n        "/api/v1/auth/password-reset/confirm",\n    ]\n    with TestClient(_test_app()) as client:\n        for path in paths:\n            assert client.post(path).status_code == 200\n            assert client.post(path).status_code == 200\n            limited = client.post(path)\n            assert limited.status_code == 429\n            assert int(limited.headers["Retry-After"]) >= 1\n