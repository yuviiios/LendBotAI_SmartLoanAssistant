from uuid import uuid4

from fastapi.testclient import TestClient

from app.main import app


def test_car_consultation_clarifies_amount_and_resumes_after_budget_question():
    client = TestClient(app)
    session_id = str(uuid4())

    def send(message):
        response = client.post("/api/chat", json={"session_id": session_id, "message": message})
        assert response.status_code == 200
        return response.json()

    assert "borrow for" in send("hi")["reply"]
    car = send("need loan for car")
    assert "car purchase" in car["reply"]
    ambiguous = send("45k")
    assert "monthly income" in ambiguous["reply"]
    assert "loan_amount" not in ambiguous["state"]

    send("15L")
    help_reply = send("Help me decide")
    assert "comfortable paying" in help_reply["reply"]
    selected = send("45 months")
    assert selected["state"]["tenure_months"] == 45
    assert selected["repayment_cards"][0]["months"] == 45
    assert len(selected["repayment_cards"]) == 1
    assert "selected 45 months" in selected["reply"]

    fees = send("What are the processing fees?")
    assert "processing fee" in fees["reply"]
    assert fees["repayment_cards"] == []
    assert fees["state"]["tenure_months"] == 45

    application = send("Start application")
    assert application["state"]["tenure_months"] == 45
    assert application["state"]["loan_amount"] == 1500000
    assert application["repayment_cards"] == []
