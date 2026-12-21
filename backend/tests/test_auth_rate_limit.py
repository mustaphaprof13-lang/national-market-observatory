from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.rate_limit import AuthRateLimitMiddleware


def test_auth_endpoints_return_429_after_configured_limit():
    test_app = FastAPI()
    test_app.add_middleware(AuthRateLimitMiddleware, limit=2, window_seconds=60)

    @test_app.post("/api/v1/auth/login")
    def login():
        return {"ok": True}

    @test_app.post("/api/v1/auth/register")
    def register():
        return {"ok": True}

    with TestClient(test_app) as client:
        first = client.post("/api/v1/auth/login")
        second = client.post("/api/v1/auth/login")
        third = client.post("/api/v1/auth/login")
        separate_path = client.post("/api/v1/auth/register")

    assert first.status_code == 200
    assert second.status_code == 200
    assert third.status_code == 429
    assert int(third.headers["Retry-After"]) >= 1
    assert separate_path.status_code == 200
