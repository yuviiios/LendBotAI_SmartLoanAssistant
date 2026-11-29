from uuid import uuid4

from fastapi.testclient import TestClient

from app.main import app


def test_only_owner_can_restore_or_update_chat_and_download_letter():
    owner, stranger = TestClient(app), TestClient(app)
    session = str(uuid4())
    path = "/api/chat/" + session
    def send(message, revision):
        return owner.post("/api/chat", json=dict(message=message, session_id=session, revision=revision))

    assert send("ABCDE1234F salary 60000 and loan 100000 for 24 months", 0).status_code == 200
    snapshot = owner.get(path)
    assert "ABCDE1234F" not in snapshot.text
    assert snapshot.json()["state"]["estimated_emi"] > 0
    assert stranger.get(path).status_code == 404
    assert stranger.get("/api/chat/history/" + session).status_code == 404
    assert stranger.post("/api/chat", json=dict(message="yes", session_id=session)).status_code == 404
    for revision, msg in enumerate(["yes", "0000000001", "11 Demo Lane"], 1):
        response = send(msg, revision)
        assert response.status_code == 200
    decision = response.json()["state"]["decision"]
    link = decision["result"]["document"]["download_url"]
    assert stranger.get(link).status_code == 404
    assert owner.get(link).status_code == 200
    assert "11 Demo Lane" not in owner.get(path).text
    assert "0000000001" not in owner.get(path).text
    assert send("yes", 4).json()["state"]["decision"] == decision
