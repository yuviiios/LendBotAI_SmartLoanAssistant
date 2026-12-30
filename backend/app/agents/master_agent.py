from app.agents.loan_graph import compile_workflow, worker_event
from app.services.access import principal
from app.services.applications import open_application, recent_request_key, save_decision
from app.services.privacy import indian_currency_text
from typing import Dict, Any
from app.services.customer_directory import active_profile, find_customer, use_profile
from app.core.logger import StructuredLogger

logger = StructuredLogger("MasterAgent")


class MasterAgent:
    def __init__(self, sales_agent, kyc_agent, credit_agent, sanction_agent):
        self.sales_agent = sales_agent
        self.kyc_agent = kyc_agent
        self.credit_agent = credit_agent
        self.sanction_agent = sanction_agent
        self.workflow = compile_workflow(self)

    # ----------------------------------------------------------
    # Stage-by-stage methods — called by ChatAgent at each step
    # ----------------------------------------------------------

    def consult_sales(self, loan_amount: float, tenure_months: int, monthly_income: float) -> Dict[str, Any]:
        logger.info("Sales agent consulted")
        return self.sales_agent.process_request(
            loan_amount=loan_amount,
            tenure_months=tenure_months,
            monthly_income=monthly_income,
        )

    async def consult_kyc(self, pan: str, phone: str, address: str) -> Dict[str, Any]:
        logger.info("KYC agent consulted")
        return await self.kyc_agent.verify_kyc(pan, phone, address)

    async def consult_credit(self, pan: str, loan_amount: float, tenure: int) -> dict:
        score = await self.credit_agent.fetch_credit_score(pan)
        limit = await self.credit_agent.fetch_offer_limit(pan)
        if limit is None or score is None:
            return {"status": "ESCALATE", "reason_code": "MISSING_RECORD",
                    "reason": "The offer or credit record could not be retrieved."}
        return self.credit_agent.evaluate_eligibility(
            score=score, loan_amount=loan_amount, tenure=tenure,
            preapproved_limit=limit,
            annual_rate=self.sales_agent.supported_products["personal_loan"]["interest_rate"],
        )

    def consult_sanction(self, credit_decision: Dict[str, Any]) -> Dict[str, Any]:
        logger.info("Sanction agent consulted")
        return self.sanction_agent.sanction_loan(credit_decision)

    def get_product_info(self) -> Dict[str, Any]:
        return self.sales_agent.explain_products()

    def validate_pan(self, pan: str) -> Dict[str, Any]:
        return self.kyc_agent.validate_pan_format(pan)

    def validate_loan_params(self, loan_amount: float, tenure_months: int) -> Dict[str, Any]:
        return self.sales_agent.validate_loan_parameters(loan_amount, tenure_months)

    # ----------------------------------------------------------
    # Shared processing pipeline for confirmed chat and direct applications
    # ----------------------------------------------------------

    async def process_loan_application(
        self,
        pan: str,
        loan_amount: float,
        tenure_months: int,
        monthly_income: float,
        is_preapproved: bool = False,
        request_key: str | None = None,
        deduplicate_legacy: bool = False,
        phone: str = "", address: str = "", purpose: str | None = None,
    ) -> Dict[str, Any]:

        inputs = dict(owner_digest=principal.get(), phone=phone, address=address, pan=pan.strip().upper(), loan_amount=loan_amount,
                      tenure_months=tenure_months, monthly_income=monthly_income)
        if purpose:
            inputs["purpose"] = purpose
        if profile := active_profile.get():
            inputs["profile"] = profile.model_dump()
        if request_key is None and deduplicate_legacy:
            request_key = recent_request_key(inputs)
        row = open_application(inputs, request_key)
        if decision := row["decision"]:
            return self.salary_outcome(decision) if decision.get("slip_digest") else decision
        return await self.run_application(row)

    def salary_outcome(self, decision):
        """Provide a canonical transcript message, including for legacy applications."""
        if "salary_outcome_message" in decision:
            return decision
        result = decision["result"]
        if result["status"] == "SANCTIONED":
            terms = result["terms"]
            message = (f"Salary verified. Your loan is approved for ₹{terms['loan_amount']:,.0f} "
                       f"over {terms['tenure_months']} months. Monthly EMI: ₹{result['approved_emi']:,.2f}.")
        else:
            ceiling = next((check["salary_ceiling"] for check in reversed(decision.get("checks", []))
                            if "salary_ceiling" in check), None)
            result = dict(result, salary_ceiling=ceiling)
            decision = dict(decision, result=result)
            decision.pop("counter_offer", None)
            offer = self.sales_agent.counter_offer(result, self.credit_agent.calculate_emi)
            if offer:
                decision["counter_offer"] = offer
            message = " ".join(filter(None, [result.get("reason"), (offer or {}).get("summary")]))
        return dict(decision, salary_outcome_message=indian_currency_text(message))

    async def run_application(self, row, **evidence):
        digest = evidence.pop("slip_digest", None)
        if digest:
            evidence["trace"] = [*(row["decision"].get("trace", [])), "SALARY_VERIFIED"]
        with use_profile(row["inputs"].get("profile")):
            state = await self.workflow.ainvoke(dict(row["inputs"], application_id=row["id"], **evidence))
        decision = {"stage": state["stage"], "result": state["result"], "application_id": row["id"]}
        decision["trace"] = state["trace"]
        decision["checks"] = [*(row["decision"] or {}).get("checks", []), *state.get("checks", [])]
        previous = row["decision"] or {}
        if not digest or previous.get("events"):
            prior_events = [*previous["events"], worker_event("SALARY_VERIFIED", "VERIFIED")] if digest else []
            decision["events"] = prior_events + state["events"]
        if state.get("counter_offer"):
            decision["counter_offer"] = state["counter_offer"]
        if state["result"].get("status") == "HOLD":
            if row["inputs"].get("profile"):
                decision["sample_slip_url"] = f"/api/applications/{row['id']}/sample-slip"
            else:
                customer = find_customer(row["inputs"]["pan"])
                decision["sample_slip_url"] = f"/api/mock/slips/{customer.customer_id}.pdf"
        if digest:
            decision["slip_digest"] = digest
            decision = self.salary_outcome(decision)
        pdf = self.sanction_agent.render_pdf(state["result"]) if state["stage"] == "SANCTION" else None
        return save_decision(row, decision, pdf)
