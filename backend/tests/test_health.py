from fastapi.testclient import TestClient

from app.main import app


def test_health_checks_the_database(monkeypatch):
    client = TestClient(app)
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["database"] == "ok"

    monkeypatch.setenv("DATABASE_URL", "")
    response = client.get("/health")
    assert response.status_code == 503
    assert response.json() == {"status": "unavailable", "database": "unavailable"}
