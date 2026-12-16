import os
import pytest
import pytest
from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)

# FIX: build absolute path to app/static/outputs/ based on this file's
# location — works regardless of where pytest is run from.
#
# __file__  = .../backend/tests/test_api_apply_loan.py
# [0] dirname  = .../backend/tests/
# [1] dirname  = .../backend/
# then join    = .../backend/app/static/outputs/
#
# The old code used os.makedirs("app/static/outputs") which is a relative
# path — it resolves based on whatever the current working directory is
# when pytest runs, which may not be backend/. This caused FileNotFoundError
# because the directory was created in the wrong place.
STATIC_OUTPUT_DIR = os.path.join(
    os.path.dirname(os.path.dirname(__file__)),
    "app", "static", "outputs"
)


def test_apply_loan_happy_path():
    """
    Full happy path end-to-end through the real API.
    PAN ABCDE1234F → score 780 → KYC verified → all docs present
    → AUTO_APPROVE → SANCTIONED.
    """
    os.makedirs(STATIC_OUTPUT_DIR, exist_ok=True)

    payload = {
        "phone": "0000000001", "address": "11 Demo Lane", "pan": "ABCDE1234F",
        "loan_amount": 100000,
        "tenure_months": 24,
        "monthly_income": 60000,
        "is_preapproved": False,
    }

    response = client.post("/api/apply-loan", json=payload)

    assert response.status_code == 200

    data = response.json()

    assert data["status"] == "SUCCESS"
    assert data["stage"] == "SANCTION"
    assert data["data"]["status"] == "SANCTIONED"
    assert "sanction_id" in data["data"]
    assert data["data"]["approved_emi"] is not None
    assert data["data"]["terms"]["tenure_months"] == 24


def test_apply_loan_kyc_failure():
    """
    Unknown PAN → CRMService returns kyc_verified: False → KYC FAILED.
    """
    payload = {
        "pan": "BADKY00000",
        "loan_amount": 100000,
        "tenure_months": 24,
        "monthly_income": 60000,
        "is_preapproved": False,
    }

    response = client.post("/api/apply-loan", json=payload)

    assert response.status_code == 200

    data = response.json()

    assert data["status"] == "FAILURE"
    assert data["stage"] == "KYC"
    assert data["error"]["code"] in ["FAILED", "INCOMPLETE"]
    assert data["error"]["message"] is not None


def test_apply_loan_low_credit_score():
    """
    PAN LOWSC0000X → score 650 → KYC passes → credit REJECT.
    """
    os.makedirs(STATIC_OUTPUT_DIR, exist_ok=True)

    payload = {
        "phone": "0000000003", "address": "7 Model Street", "pan": "LOWSC0000X",
        "loan_amount": 100000,
        "tenure_months": 24,
        "monthly_income": 60000,
        "is_preapproved": False,
    }

    response = client.post("/api/apply-loan", json=payload)

    assert response.status_code == 200

    data = response.json()

    assert data["status"] == "FAILURE"
    assert data["stage"] == "CREDIT"
    assert data["error"]["code"] == "REJECT"


def test_apply_loan_invalid_amount():
    """
    Loan amount of 5,000,000 exceeds max product limit of 2,000,000
    → SalesAgent rejects before KYC or credit runs.
    """
    payload = {
        "phone": "0000000001", "address": "11 Demo Lane", "pan": "ABCDE1234F",
        "loan_amount": 5000000,
        "tenure_months": 24,
        "monthly_income": 60000,
        "is_preapproved": False,
    }

    response = client.post("/api/apply-loan", json=payload)

    assert response.status_code == 200

    data = response.json()

    assert data["status"] == "FAILURE"
    assert data["stage"] == "SALES"
    assert data["error"]["code"] == "REJECT"


def test_apply_loan_returns_the_counter_offer_with_the_decline():
    response = client.post("/api/apply-loan", json={
        "phone": "0000000001", "address": "11 Demo Lane", "pan": "ABCDE1234F",
        "loan_amount": 500000, "tenure_months": 24, "monthly_income": 60000,
    })

    body = response.json()
    assert response.status_code == 200
    assert body["status"] == "FAILURE" and body["error"]["code"] == "REJECT"
    assert body["data"]["reason_code"] == "ABOVE_MAXIMUM"
    assert body["data"]["counter_offer"]["loan_amount"] == 400000



def test_preapproved_application_flags_emi_above_declared_income():
    response = TestClient(app).post("/api/apply-loan", json={
        "pan": "ABCDE1234F", "phone": "0000000001", "address": "11 Demo Lane",
        "loan_amount": 200000, "tenure_months": 6, "monthly_income": 1,
    })
    result = response.json()["data"]
    assert result["status"] == "SANCTIONED"
    assert result["approved_emi"] == 34707.60
    assert "stated monthly income" in result["affordability_warning"]



def test_keyed_retry_and_intentional_repeat():
    from uuid import uuid4

    client = TestClient(app)
    request = {"pan": "ABCDE1234F", "phone": "0000000001", "address": "11 Demo Lane",
               "loan_amount": 100000, "tenure_months": 24, "monthly_income": 60000}
    key = str(uuid4())
    response = client.post("/api/apply-loan", json=request, headers={"Idempotency-Key": key})
    assert response.json()["status"] == "SUCCESS"
    assert client.post("/api/apply-loan", json=dict(request, request_id=key)).json() == response.json()
    assert client.post("/api/apply-loan", json=dict(request, request_id=key, loan_amount=90000)).status_code == 409
    new_id = str(uuid4())
    assert client.post("/api/apply-loan", json=dict(request, request_id=new_id),
                       headers={"Idempotency-Key": key}).status_code == 400
    fresh = client.post("/api/apply-loan", json=dict(request, request_id=new_id))
    assert fresh.json()["data"]["application_id"] != response.json()["data"]["application_id"]


@pytest.mark.parametrize("amount, status", [("NaN", 422), ("Infinity", 422), (1e308, 200)])
def test_extreme_principals_are_handled_without_a_server_error(amount, status):
    response = TestClient(app).post("/api/apply-loan", json={
        "pan": "ABCDE1234F", "phone": "0000000001", "address": "11 Demo Lane",
        "loan_amount": amount, "tenure_months": 24, "monthly_income": 60000,
    })
    assert response.status_code == status
    if status == 200:
        assert response.json()["stage"] == "SALES"
        assert response.json()["status"] == "FAILURE"
