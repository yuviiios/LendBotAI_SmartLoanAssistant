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



def test_database_outage_returns_retryable_http_error(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "")
    response = TestClient(app).post("/api/chat", json={"session_id": "outage", "message": "Hello"})
    assert response.status_code == 503
    assert response.headers["Retry-After"] == "5"
