from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from app.agents.chat_agent import ChatAgent
from app.dependencies import get_master_agent
from app.main import app
from app.services.customer_directory import customers_by_pan
from app.agents.loan_graph import validate_transition


def test_loan_graph_rejects_illegal_stage_transition():
    validate_transition("CREDIT", "SALES_REVIEW")
    with pytest.raises(ValueError, match="CREDIT -> KYC"):
        validate_transition("CREDIT", "KYC")


def test_mock_systems_share_customer_ids():
    client = TestClient(app)
    records = customers_by_pan()
    assert len({c.customer_id for c in records.values()}) >= 10
    for customer in records.values():
        for system, field in [("offers", "preapproved_limit"), ("crm", "address"), ("bureau", "credit_score")]:
            payload = client.get(f"/api/mock/{system}/{customer.pan}").json()
            assert payload["customer_id"] == customer.customer_id
            assert payload[field] == getattr(customer, field)
    for system in ["offers", "crm", "bureau"]:
        assert client.get(f"/api/mock/{system}/ZZZZZ1234Z").status_code == 404


def test_claimed_income_and_client_flag_cannot_skip_required_evidence():
    response = TestClient(app).post("/api/apply-loan", json={
        "phone": "0000000001", "address": "11 Demo Lane", "pan": "ABCDE1234F", "monthly_income": 999999, "loan_amount": 300000,
        "tenure_months": 24, "is_preapproved": True, "verified_monthly_salary": 999999,
    })
    assert response.status_code == 200
    result = response.json()
    assert result["status"] == "PENDING"
    assert result["data"]["reason_code"] == "SALARY_SLIP_REQUIRED"


@pytest.mark.asyncio
async def test_chat_waits_for_evidence_instead_of_closing():
    chat = ChatAgent(get_master_agent(), Mock())
    state = {"stage": "HUMAN_REVIEW", "phone": "0000000001", "address": "11 Demo Lane", "pan": "ABCDE1234F", "monthly_income": 999999,
             "loan_amount": 300000, "tenure_months": 24}
    result = await chat.handle_message("yes", state)
    assert result["state"]["stage"] == "AWAITING_SALARY_SLIP"
    assert result["decision"]["result"]["reason_code"] == "SALARY_SLIP_REQUIRED"
    assert "sanction_letter_url" not in result


@pytest.mark.parametrize("phone,address", [("0000000001", "wrong address"), ("0000000002", "11 Demo Lane")])
def test_contact_mismatch_cannot_be_sanctioned(phone, address):
    result = TestClient(app).post("/api/apply-loan", json={
        "pan": "ABCDE1234F", "phone": phone, "address": address, "monthly_income": 60000,
        "loan_amount": 100000, "tenure_months": 24,
    }).json()
    assert result["stage"] == "KYC" and result["status"] == "FAILURE"
    assert result["data"] is None


@pytest.mark.asyncio
async def test_graph_hands_excess_principal_back_to_sales():
    master = get_master_agent()
    decision = await master.process_loan_application(
        pan="ABCDE1234F", phone="0000000001", address="11 Demo Lane",
        monthly_income=130000, loan_amount=1200000, tenure_months=36)
    assert decision["trace"] == ["SALES", "KYC", "CREDIT", "SALES_REVIEW"]
    assert decision["result"]["reason_code"] == "ABOVE_MAXIMUM"
    offer = decision["counter_offer"]
    assert offer["loan_amount"] == 2 * decision["result"]["preapproved_limit"] == 400000
    assert offer["requires_slip"]
    assert offer["emi"] == master.credit_agent.calculate_emi(400000, 14, 36)
