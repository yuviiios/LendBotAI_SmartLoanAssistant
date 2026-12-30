from datetime import datetime, timezone
from operator import add
from typing import Annotated, Literal, TypedDict

from langgraph.graph import END, START, StateGraph

from app.services.customer_directory import find_customer


ApplicationStage = Literal["SALES", "KYC", "CREDIT", "SANCTION", "SALES_REVIEW"]
LOAN_TRANSITIONS = {
    "START": {"SALES", "CREDIT"},
    "SALES": {"KYC", "END"},
    "KYC": {"CREDIT", "END"},
    "CREDIT": {"SANCTION", "SALES_REVIEW", "END"},
    "SALES_REVIEW": {"END"},
    "SANCTION": {"END"},
}


def validate_transition(source: str, target: str) -> None:
    """Reject workflow routes not allowed by the lending lifecycle."""
    if target not in LOAN_TRANSITIONS.get(source, set()):
        raise ValueError(f"Invalid loan workflow transition: {source} -> {target}")


def worker_event(step, status, **details):
    return dict(step=step, status=status, timestamp=datetime.now(timezone.utc).isoformat(), **details)


class LoanState(TypedDict, total=False):
    application_id: str
    phone: str
    address: str
    pan: str
    loan_amount: float
    monthly_income: float
    tenure_months: int
    verified_salary: float
    previous_credit: dict
    stage: ApplicationStage
    result: dict
    counter_offer: dict
    trace: Annotated[list[str], add]
    checks: Annotated[list[dict], add]
    events: Annotated[list[dict], add]


def compile_workflow(master):
    def sales(s):
        result = master.consult_sales(s["loan_amount"], s["tenure_months"], s["monthly_income"])
        return {"trace": ["SALES"], "stage": "SALES", "result": result,
                "events": [worker_event("SALES", result.get("status"))]}

    async def kyc(s):
        result = await master.consult_kyc(s["pan"], s.get("phone", ""), s.get("address", ""))
        return {"trace": ["KYC"], "stage": "KYC", "result": result,
                "events": [worker_event("KYC", result["status"])]}

    async def credit(s):
        if "previous_credit" in s:
            quote = s["previous_credit"]
            decision = master.credit_agent.evaluate_eligibility(
                score=quote["score"], loan_amount=quote["loan_amount"], tenure=quote["tenure"],
                preapproved_limit=quote["preapproved_limit"], annual_rate=quote["annual_rate"],
                verified_monthly_salary=s["verified_salary"])
        else:
            decision = await master.consult_credit(s["pan"], s["loan_amount"], s["tenure_months"])
        check = {key: decision[key] for key in (
            "status", "reason", "reason_code", "score", "emi", "loan_amount", "tenure",
            "annual_rate", "preapproved_limit") if key in decision}
        if "previous_credit" not in s and "score" in check:
            check["sources"] = ["bureau", "offers"]
        if "verified_salary" in s:
            check["salary_ceiling"] = s["verified_salary"] / 2
        if "salary_ceiling" in check:
            decision = dict(decision, salary_ceiling=check["salary_ceiling"])
        return {"trace": ["CREDIT"], "stage": "CREDIT", "result": decision,
                "checks": [check], "events": [worker_event("CREDIT", decision["status"], check=check)]}

    def sanction(s):
        customer = find_customer(s["pan"])
        credit = s["result"]
        result = master.consult_sanction(dict(credit, application_id=s["application_id"],
                                             customer_name=customer.name))
        if credit["status"] == "AUTO_APPROVE" and credit["emi"] >= s["monthly_income"]:
            result["affordability_warning"] = (
                "The monthly EMI meets or exceeds your stated monthly income. "
                "Consider a smaller amount or a longer term before borrowing."
            )
        return {"trace": ["SANCTION"], "stage": "SANCTION", "result": result,
                "events": [worker_event("SANCTION", result["status"])]}

    def revise(s):
        offer = master.sales_agent.counter_offer(s["result"], master.credit_agent.calculate_emi)
        return {"trace": ["SALES_REVIEW"], "counter_offer": offer,
                "events": [worker_event("SALES_REVIEW", "OFFERED" if offer else "NO_OFFER")]}

    def after_credit(s):
        if s["result"]["status"] in ("AUTO_APPROVE", "CONDITIONAL_APPROVE"):
            validate_transition("CREDIT", "SANCTION")
            return "sanction"
        if s["result"].get("reason_code") in ("ABOVE_MAXIMUM", "EMI_TOO_HIGH"):
            validate_transition("CREDIT", "SALES_REVIEW")
            return "revise"
        validate_transition("CREDIT", "END")
        return END

    graph = StateGraph(LoanState)
    for name, worker in [("sales", sales), ("kyc", kyc), ("credit", credit), ("sanction", sanction), ("revise", revise)]:
        graph.add_node(name, worker)
    def from_start(s):
        target = "CREDIT" if "previous_credit" in s else "SALES"
        validate_transition("START", target)
        return target.lower()

    def after_sales(s):
        target = "END" if s["result"].get("status") == "REJECT" else "KYC"
        validate_transition("SALES", target)
        return END if target == "END" else target.lower()

    def after_kyc(s):
        target = "CREDIT" if s["result"]["status"] == "VERIFIED" else "END"
        validate_transition("KYC", target)
        return END if target == "END" else target.lower()

    graph.add_conditional_edges(START, from_start)
    graph.add_conditional_edges("sales", after_sales)
    graph.add_conditional_edges("kyc", after_kyc)
    graph.add_conditional_edges("credit", after_credit)
    graph.add_edge("revise", END)
    graph.add_edge("sanction", END)
    return graph.compile()
