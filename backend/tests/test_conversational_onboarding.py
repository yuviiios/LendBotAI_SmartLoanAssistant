from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.nlp.applicant_slots import applicant_slots
from app.services.applications import load_application


def test_contact_extraction_preserves_separate_financial_values():
    values, terms = applicant_slots(
        "my name is Demo User, address is 12 Demo Lane, phone is 0000000012, salary is 30k", None)
    assert values == dict(name="Demo User", address="12 Demo Lane", phone="0000000012")
    assert "30k" in terms and "12 Demo" not in terms


def test_out_of_scope_question_gets_lending_redirect_without_changing_application():
    client = TestClient(app)
    session = str(uuid4())
    response = client.post("/api/chat", json=dict(session_id=session, revision=0,
                         message="How do I cook pasta?"))
    assert response.status_code == 200
    body = response.json()
    assert "personal-loan options" in body["reply"]
    assert body["state"]["stage"] == "CONSULTATION"
    assert "loan_amount" not in body["state"]


def test_loan_details_are_still_parsed_from_mixed_or_unfamiliar_messages():
    client = TestClient(app)
    session = str(uuid4())
    response = client.post("/api/chat", json=dict(session_id=session, revision=0,
                         message="I need 2 lakh for a loan and I like cooking pasta"))
    assert response.status_code == 200
    body = response.json()
    assert body["state"]["loan_amount"] == 200000
    assert "estimated EMI" in body["reply"]


def test_purpose_discovery_is_carried_into_repayment_comparison():
    from app.agents.chat_agent import ChatAgent

    class Sales:
        supported_products = {"personal_loan": {"interest_rate": 14, "processing_fee": "1-2%",
            "fee_min_pct": 1, "fee_max_pct": 2, "min_tenure": 6, "max_tenure": 60}}

        @staticmethod
        def discovery_focus(message, llm):
            return "wedding" if "wedding" in message else "general"

        @staticmethod
        def comparison_intro(purpose):
            return "For a wedding budget, leave room for costs beyond the EMI. " if purpose == "wedding" else ""

    class Credit:
        @staticmethod
        def calculate_emi(amount, rate, months):
            return 10000

    class Master:
        sales_agent = Sales()
        credit_agent = Credit()

        @staticmethod
        def get_product_info():
            return {"products": [{"interest_rate": "14% p.a.", "processing_fee": "1-2%", "prepayment": "Allowed"}]}

        @staticmethod
        def validate_loan_params(amount, months):
            return {"status": "VALID"}

    class LLM:
        configured = False

        @staticmethod
        def chat_json(**kwargs):
            raise AssertionError("Clear purpose should be classified by deterministic phrase matching")

    agent = ChatAgent(Master(), LLM())
    state = {"stage": "CONSULTATION", "loan_amount": 300000, "discovery_asked": True}
    result = __import__("asyncio").run(agent.handle_message("wedding", state, []))
    assert state["purpose"] == "wedding"
    assert "For a wedding budget" in result["reply"]
    assert state["comparison_months"] == [6, 33, 60]


def test_form_free_application_and_restored_pending_action():
    client = TestClient(app)
    session = str(uuid4())
    revision = 0

    def turn(msg):
        nonlocal revision
        response = client.post("/api/chat", json=dict(session_id=session, revision=revision, message=msg))
        assert response.status_code == 200, response.text
        revision = response.json()["revision"]
        return response.json()

    assert "How much" in turn("Can I afford a loan with a 30k salary?")["reply"]
    first = turn("I need 1 lakh for education")
    assert "stated income" in first["reply"] and "PAN" not in first["reply"]
    assert first["state"]["comparison_months"] == [7, 34, 60]
    turn("24 months")
    assert "PAN" in turn("apply")["reply"]
    turn("what is the rate?")
    result = turn("SYNTH1234X, my name is Demo Applicant, phone is 0000000012")
    assert result["state"]["stage"] == "DRAFT_ADDRESS"
    assert result["user_message"] == "SYNTH1234X · Demo Applicant"
    saved = client.get("/api/chat/" + session).json()
    assert saved["state"]["stage"] == "DRAFT_ADDRESS"
    assert "Application Summary" in turn("12 Demo Road")["reply"]
    result = turn("change purpose to travel")
    assert "travel" in result["reply"]
    submitted = turn("yes")["state"]["decision"]
    record = load_application(submitted["application_id"])
    assert record["inputs"]["purpose"] == "travel"
    assert record["inputs"]["monthly_income"] == 30000
    assert record["inputs"]["profile"]["monthly_salary"] != 30000
    assert record["inputs"]["profile"]["pan"] == "SYNTH1234X"
    assert turn("yes")["state"]["decision"]["application_id"] == submitted["application_id"]


def test_preset_commands_are_optional():
    client = TestClient(app)
    session = str(uuid4())
    def send(message):
        return client.post("/api/chat", json=dict(session_id=session, message=message)).json()
    assert "C001" in send("demo customers")["reply"]
    assert send("C001")["state"]["stage"] == "COLLECT_INCOME"

def test_short_tenure_and_an_interruption_keep_volunteered_details():
    client = TestClient(app)
    session = str(uuid4())
    def send(text):
        return client.post("/api/chat", json=dict(session_id=session, message=text)).json()
    send("I need 2 lakh")
    reply = send("24")
    assert reply["state"]["tenure_months"] == 24
    result = send("My salary is 30k, what is the fee?")
    assert "processing fee" in result["reply"]
    reply = send("apply")
    assert reply["state"]["stage"] == "COLLECT_PAN"
    assert (reply["state"]["loan_amount"], reply["state"]["tenure_months"]) == (200000, 24)


@pytest.mark.parametrize("reply", ["I do not want to apply yet", "Don't start my application",
                                     "What happens if I apply?", "Not ready to apply"])
def test_application_starts_only_after_affirmative_intent(reply):
    client = TestClient(app)
    session = str(uuid4())

    def turn(message):
        return client.post("/api/chat", json=dict(session_id=session, message=message)).json()

    turn("I need 1 lakh for education")
    turn("24 months")
    assert turn(reply)["state"]["stage"] == "CONSULTATION"
    assert turn("yes")["state"]["stage"] == "CONSULTATION"
    assert turn("I'd like to apply for a personal loan")["state"]["stage"] == "COLLECT_INCOME"


def test_hypothetical_quote_preserves_the_application_draft():
    client = TestClient(app)
    session = str(uuid4())

    def turn(message):
        return client.post("/api/chat", json=dict(session_id=session, message=message)).json()

    turn("My salary is 30k")
    turn("I need 1 lakh for education")
    selected = turn("24 months")["state"]
    quote = turn("What if I borrow 2 lakh for 36 months with a 60k salary?")
    assert "36 months at" in quote["reply"]
    assert [(card["amount"], card["months"]) for card in quote["repayment_cards"]] == [(200000, 36)]
    assert quote["state"]["estimated_emi"] == selected["estimated_emi"]
    restored = client.get(f"/api/chat/{session}").json()
    assert restored["history"][-1]["repayment_cards"] == quote["repayment_cards"]
    state = turn("apply")["state"]
    assert (state["loan_amount"], state["tenure_months"], state["stage"]) == (100000, 24, "COLLECT_PAN")


def test_selecting_a_quoted_option_uses_its_amount_and_tenure():
    client = TestClient(app)
    session = str(uuid4())

    def turn(message):
        return client.post("/api/chat", json=dict(session_id=session, message=message)).json()

    quote = turn("What if I borrow 2 lakh for 36 months?")
    assert "loan_amount" not in quote["state"]
    selected = turn("first one")["state"]
    assert (selected["loan_amount"], selected["tenure_months"]) == (200000, 36)


def test_resume_previously_hidden_name_at_old_purpose_question():
    from app.api.chat_routes import resume_chat

    row = {"state": {"stage": "COLLECT_PURPOSE", "journey": "personal", "name": "Sample Applicant",
                     "pan": "SYNTH1234X", "loan_amount": 100000, "tenure_months": 24, "monthly_income": 30000},
           "history": [{"role": "assistant", "content": "What name should we put on your application?"},
                       {"role": "user", "content": "[applicant details supplied]"},
                       {"role": "assistant", "content": "What would you use the loan for?"}]}
    resume_chat(row)
    assert row["state"]["stage"] == "DRAFT_PHONE"
    assert row["history"][-2]["content"] == "Sample Applicant"
    assert "phone" in row["history"][-1]["content"]


def test_marriage_flow_waits_for_income_and_preserves_terms():
    client = TestClient(app)
    session = str(uuid4())
    for revision, message in enumerate(["Hey", "I need 1750000 loan for marriage", "18 months", "yes", "150000"]):
        response = client.post("/api/chat", json=dict(session_id=session, revision=revision, message=message))
        assert response.status_code == 200, response.text
        body = response.json()
        if revision == 2:
            assert body["repayment_cards"][0]["months"] == 18
        if revision == 3:
            assert body["state"]["stage"] == "COLLECT_INCOME"
            assert "income" in body["reply"]
        if revision >= 2:
            assert body["state"]["tenure_months"] == 18
            assert body["state"]["loan_amount"] == 1750000
            assert body["state"]["estimated_emi"] > 0
    saved = client.get("/api/chat/" + session).json()
    assert len(saved["history"]) == 10
    assert body["state"]["stage"] == "COLLECT_PAN"
