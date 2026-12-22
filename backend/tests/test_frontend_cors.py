from fastapi.testclient import TestClient

from app.main import app


def test_frontend_origin_can_preflight_authenticated_api_requests():
    with TestClient(app) as client:
        response = client.options(
            "/api/v1/products/me",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "authorization,content-type",
            },
        )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert "authorization" in response.headers["access-control-allow-headers"].lower()
