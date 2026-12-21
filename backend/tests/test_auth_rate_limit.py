from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.rate_limit import AuthRateLimitMiddleware
from app.main import app


def test_auth_endpoints_return_429_after_configured_limit(monkeypatch):
    monkeypatch.setattr(settings, "auth_rate_limit", 2)
    # Reset the process-local test bucket so this test is isolated.
    for middleware in app.user_middleware:
        if middleware.cls is AuthRateLimitMiddleware:
            middleware.kwargs["limit"] = 2
    limiter = next(
        middleware for middleware in app.middleware_stack.app.user_middleware
        if middleware.cls is AuthRateLimitMiddleware
    ) if hasattr(app.middleware_stack, "app") else None
    if limiter is not None:
        limiter.kwargs["limit"] = 2

    with TestClient(app) as client:
        first = client.post("/api/v1/auth/login", json={})
        second = client.post("/api/v1/auth/login", json={})
        third = client.post("/api/v1/auth/login", json={})

    assert first.status_code == 422
    assert second.status_code == 422
    assert third.status_code == 429
    assert int(third.headers["Retry-After"]) >= 1
