from fastapi.testclient import TestClient

from app.main import app


def test_health_endpoint():
    with TestClient(app) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["success"] is True
    assert response.json()["data"]["status"] == "ok"


def test_categories_endpoint_returns_successful_list():
    with TestClient(app) as client:
        response = client.get("/api/v1/categories")

    assert response.status_code == 200
    payload = response.json()
    assert payload["success"] is True
    assert isinstance(payload["data"], list)


def test_products_endpoint_returns_pagination_metadata():
    with TestClient(app) as client:
        response = client.get("/api/v1/products?limit=5&offset=0")

    assert response.status_code == 200
    payload = response.json()
    assert payload["success"] is True
    assert isinstance(payload["data"], list)
    assert payload["meta"]["limit"] == 5
    assert payload["meta"]["offset"] == 0


def test_products_endpoint_rejects_invalid_pagination():
    with TestClient(app) as client:
        response = client.get("/api/v1/products?limit=500")

    assert response.status_code == 422


def test_missing_product_returns_404():
    missing_id = "00000000-0000-0000-0000-000000000000"
    with TestClient(app) as client:
        response = client.get(f"/api/v1/products/{missing_id}")

    assert response.status_code == 404
