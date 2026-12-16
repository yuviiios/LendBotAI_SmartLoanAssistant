from uuid import uuid4

from fastapi.testclient import TestClient

from app.main import app


def test_salary_resume_claim_is_atomic_for_same_revision():
    from app.services.applications import claim_salary_resume, load_application

    client = TestClient(app)
    req = {"phone": "0000000001", "address": "11 Demo Lane", "pan": "ABCDE1234F", "loan_amount": 300000,
           "monthly_income": 40000, "tenure_months": 24, "request_id": str(uuid4())}
    first = client.post("/api/apply-loan", json=req).json()["data"]
    row = load_application(first["application_id"])
    digest = "a" * 64
    claimed, acquired = claim_salary_resume(row, digest)
    assert acquired and claimed["decision"]["resume_status"] == "PROCESSING"
    concurrent, acquired = claim_salary_resume(row, digest)
    assert not acquired and concurrent["decision"]["resume_digest"] == digest


def test_upload_resumes_once_and_returns_a_pdf():
    client = TestClient(app)
    req = {"phone": "0000000001", "address": "11 Demo Lane", "pan": "ABCDE1234F", "loan_amount": 300000, "monthly_income": 40000,
           "tenure_months": 24, "request_id": str(uuid4())}
    first = client.post("/api/apply-loan", json=req).json()["data"]
    url = f"/api/applications/{first['application_id']}"
    assert first["sample_slip_url"] == "/api/mock/slips/C001.pdf"
    assert first["salary_slip_upload_url"] == url + "/salary-slip"
    assert client.post("/api/apply-loan", json=req).json()["data"] == first
    assert client.get(url + "/letter").status_code == 404
    for customer, status in [("C002", 422), ("C001", 200), ("C001", 200)]:
        sample_url = first["sample_slip_url"] if customer == "C001" else f"/api/mock/slips/{customer}.pdf"
        slip = client.get(sample_url).content
        response = client.post(first["salary_slip_upload_url"], files={"file": ("slip.pdf", slip, "application/pdf")})
        assert response.status_code == status
        if status == 200:
            approval = response.json()["result"]
            assert approval["status"] == "SANCTIONED"
            assert approval["terms"]["loan_amount"] == 300000
            assert approval["customer_name"] == "Asha Rao"
            pdf = client.get(approval["document"]["download_url"])
            assert pdf.content.startswith(b"%PDF-") and pdf.headers["content-type"] == "application/pdf"
    assert client.post("/api/apply-loan", json=dict(req, loan_amount=100000)).status_code == 409


def test_unaffordable_verified_salary_issues_no_letter():
    client = TestClient(app)
    data = client.post("/api/apply-loan", json={"phone": "0000000002", "address": "24 Sample Road", "pan": "PQRSX9999Z", "loan_amount": 140000,
                       "monthly_income": 200000, "tenure_months": 12}).json()["data"]
    url = f"/api/applications/{data['application_id']}"
    slip = client.get("/api/mock/slips/C002.pdf").content
    decision = client.post(url + "/salary-slip", files={"file": ("test.pdf", slip)}).json()
    assert decision["result"]["reason_code"] == "EMI_TOO_HIGH"
    assert decision["trace"][-3:] == ["SALARY_VERIFIED", "CREDIT", "SALES_REVIEW"]
    offer = decision["counter_offer"]
    assert offer["loan_amount"] == 75000 and not offer["requires_slip"]
    assert offer["tenure_months"] == 14
    assert offer["emi"] <= 6000
    assert "75,000" in offer["summary"]
    assert client.get(url + "/letter").status_code == 404



def test_cancellation_wins_before_salary_decision_is_saved(monkeypatch):
    from app.dependencies import get_master_agent
    from app.services.applications import cancel_pending

    client = TestClient(app)
    data = client.post("/api/apply-loan", json={
        "phone": "0000000001", "address": "11 Demo Lane", "pan": "ABCDE1234F",
        "loan_amount": 300000, "monthly_income": 60000, "tenure_months": 24,
    }).json()["data"]
    master = get_master_agent()
    run_application = master.run_application

    async def cancel_then_resume(row, **evidence):
        assert cancel_pending(row["id"])["result"]["status"] == "CANCELLED"
        return await run_application(row, **evidence)

    monkeypatch.setattr(master, "run_application", cancel_then_resume)
    slip = client.get(data["sample_slip_url"]).content
    response = client.post(data["salary_slip_upload_url"], files={"file": ("slip.pdf", slip)})
    assert response.status_code == 409
    assert client.get(f"/api/applications/{data['application_id']}/letter").status_code == 404
