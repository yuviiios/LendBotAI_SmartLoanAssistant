"""Presentation contract for a single, already executed customer turn."""
import re

from app.services.privacy import indian_currency_text


def rupees(value):
    return indian_currency_text(f"₹{value:,.2f}".removesuffix(".00"))


def reply_facts(state, decision, cards, fields, reply):
    stage = state.get("stage", "CONSULTATION")
    credit = decision.get("result", {})
    offer = decision.get("counter_offer") or {}
    limit = credit.get("preapproved_limit")
    facts = {
        "stage": stage, "purpose": state.get("purpose"), "requested": state.get("loan_amount"),
        "tenure": state.get("tenure_months"), "next_required_fields": fields,
        "decision": credit.get("status"), "pre_approved_limit": limit,
        "max_with_salary_slip": limit * 2 if limit is not None else None,
        "suggested_emi": offer.get("emi"), "counter_offer": offer,
        "repayment_cards": cards, "completed_workers": decision.get("trace", []),
    }
    claims = {}
    required = []
    action = ""
    agent = "Sales"
    if stage == "COUNTER_OFFER" and offer and limit is not None:
        agent = "Sales following underwriting"
        claims["LIMIT"] = f"your pre-approved limit is {rupees(limit)}"
        claims["OFFER"] = (f"the revised request is {rupees(offer['loan_amount'])} over "
                           f"{offer['tenure_months']} months with an estimated EMI of {rupees(offer['emi'])}")
        if offer.get("requires_slip"):
            claims["OFFER"] += ", subject to a salary slip and an EMI within half your verified monthly salary"
        required = ["LIMIT", "OFFER"]
        action = ("Would either amount cover what you need, or would you like to explore different terms?"
                  if offer.get("requires_slip") else "Would the smaller amount cover what you need?")
    elif stage == "AWAITING_SALARY_SLIP":
        agent = "Underwriting"
        action = "Could you upload the sample salary slip so we can check your EMI against your verified salary?"
    elif stage == "DONE" and credit.get("status") == "SANCTIONED":
        agent = "Sanction"
        claims["OUTCOME"] = reply if reply.startswith(("You're welcome", "The annual", "The processing", "EMI is")) else (
            "your demo loan is approved and your sanction letter is ready to download")
        required = ["OUTCOME"]
    elif stage in ("DONE", "CANCELLED"):
        agent = decision.get("stage", "Master")
        claims["OUTCOME"] = credit.get("reason") or reply
        required = ["OUTCOME"]
    elif stage in ("COLLECT_PHONE", "COLLECT_ADDRESS", "CRM_CONFIRM"):
        agent = "Verification"
    elif stage == "CONSULTATION" and state.get("tenure_months") and cards:
        selected = next((card for card in cards if card["months"] == state["tenure_months"]
                         and card["amount"] == state.get("loan_amount")), None)
        if selected:
            claims["TENURE"] = f"{selected['months']} months"
            claims["EMI"] = f"{rupees(selected['emi'])} per month"
            required = ["TENURE", "EMI"]
    if not fields and not action and stage not in ("DONE", "CANCELLED"):
        question = re.search(r"([^.!?\n]*\?)\s*$", reply)
        if question:
            action = question[1].strip()
        elif stage == "HUMAN_REVIEW" and "Application Summary" not in reply:
            claims["GUIDANCE"] = reply
            required.append("GUIDANCE")
        elif stage == "HUMAN_REVIEW" and not state.get("editing"):
            action = "Would you like to confirm these terms or change a detail?"
        elif cards:
            action = "Which repayment option would you like to explore?"
        elif stage == "CONSULTATION" and not state.get("loan_amount") and "borrow" in reply:
            action = "How much would you like to borrow?"
        elif not required:
            # Preserve specific recovery instructions, edits and product answers.
            claims["GUIDANCE"] = reply
            required = ["GUIDANCE"]
    if stage == "HUMAN_REVIEW" and "Application Summary" in reply:
        claims["TERMS"] = reply.split("\nConfirm these terms")[0]
        required.append("TERMS")
    if len(cards) >= 2:
        short, long = min(cards, key=lambda c: c["months"]), max(cards, key=lambda c: c["months"])
        claims["TRADEOFF"] = (f"the {long['months']}-month option lowers the monthly EMI by "
                              f"{rupees(round(short['emi'] - long['emi'], 2))} compared with {short['months']} months")
    facts.update(active_agent=agent, next_required_action=action, claims=claims, required_claims=required)
    return facts
