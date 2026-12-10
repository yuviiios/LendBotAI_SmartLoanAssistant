from uuid import UUID
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.schemas.api_response import APIResponse, APIError
from app.dependencies import get_master_agent

router = APIRouter()


class LoanRequest(BaseModel):
    request_id: UUID | None = None
    phone: str = ""
    address: str = ""
    pan: str
    loan_amount: float = Field(gt=0, allow_inf_nan=False)
    tenure_months: int = Field(gt=0)
    monthly_income: float = Field(gt=0, allow_inf_nan=False)
    is_preapproved: bool = Field(False, deprecated=True, description="Legacy field. Offers are looked up server-side.")


@router.post("/apply-loan", response_model=APIResponse)
async def apply_loan(request: LoanRequest):
    master_agent = get_master_agent()

    try:
        result = await master_agent.process_loan_application(
            request_key=str(request.request_id) if request.request_id else None,
            phone=request.phone, address=request.address,
            pan=request.pan,
            loan_amount=request.loan_amount,
            tenure_months=request.tenure_months,
            monthly_income=request.monthly_income,
        )
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc

    stage = result.get("stage")
    payload = dict(result["result"], application_id=result["application_id"])

    if payload.get("status") == "HOLD":
        payload["sample_slip_url"] = result.get("sample_slip_url")
        payload["salary_slip_upload_url"] = f"/api/applications/{result['application_id']}/salary-slip"
        return APIResponse(status="PENDING", stage=stage, data=payload, error=None)

    if stage == "SANCTION":
        return APIResponse(status="SUCCESS", stage=stage, data=payload, error=None)

    counter_offer = result.get("counter_offer")
    if counter_offer:
        payload["counter_offer"] = counter_offer
    return APIResponse(
        status="FAILURE",
        stage=stage,
        data=payload if counter_offer else None,
        error=APIError(
            code=payload.get("status", "UNKNOWN_ERROR"),
            message=payload.get("reason", "Request could not be processed"),
        ),
    )
