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
    assert "ABCDE1234F" in snapshot.json()["history"][0]["content"]
    assert snapshot.json()["state"]["estimated_emi"] > 0
    assert owner.get(path + "/pan").json() == {"pan": "ABCDE1234F"}
    assert stranger.get(path + "/pan").status_code == 404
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


def test_pending_edit_survives_database_reopen():
    from app.services.applications import database, engine
    from app.dependencies import get_chat_agent, get_session_store

    client = TestClient(app)
    session = str(uuid4())
    for revision, msg in enumerate(["ABCDE1234F salary 23k need 2L for 12 months", "no", "tenure"]):
        assert client.post("/api/chat", json=dict(message=msg, session_id=session, revision=revision)).is_success
    database().dispose()
    engine.cache_clear()
    get_session_store.cache_clear()
    get_chat_agent.cache_clear()
    saved = client.get("/api/chat/" + session).json()
    assert saved["state"]["editing"] == "tenure_months"
    response = client.post("/api/chat", json=dict(message="24", session_id=session, revision=saved["revision"]))
    assert response.json()["state"]["tenure_months"] == 24


def test_saved_address_prompt_uses_current_wording():
    from app.services.privacy import safe_history

    old = [{"role": "assistant", "content": "What fictional street address should we use?"}]
    assert safe_history(old, {})[0]["content"] == "What’s your street address?"


def test_owner_history_shows_entered_pan_but_keeps_assistant_summary_masked():
    from app.services.privacy import safe_history

    history = [
        {"role": "user", "content": "CT*******G"},
        {"role": "assistant", "content": "PAN: CT*******G"},
    ]
    restored = safe_history(history, {"pan": "CTYPT0597G"})
    assert restored[0]["content"] == "CTYPT0597G"
    assert restored[1]["content"] == "PAN: CT*******G"


def test_application_progress_maps_authoritative_backend_stages():
    from app.services.privacy import application_progress

    assert application_progress({"stage": "AWAITING_SALARY_SLIP"}, {"result": {"status": "HOLD"}}) == {
        "stage": 2, "status": "Salary slip required"}
    assert application_progress({}, {"stage": "SANCTION", "result": {"status": "SANCTIONED"}}) == {
        "stage": 3, "status": "Approved"}
    assert application_progress({"stage": "CANCELLED"}) == {"stage": 0, "status": "Closed"}
