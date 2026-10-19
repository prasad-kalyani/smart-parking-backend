from fastapi.testclient import TestClient

from main import app

client = TestClient(app)


def test_health_returns_ok():
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"


def test_unknown_route_returns_404():
    response = client.get("/this-does-not-exist")
    assert response.status_code == 404