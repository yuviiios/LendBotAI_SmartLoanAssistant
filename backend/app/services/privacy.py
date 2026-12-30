"""Only the private workflow state contains applicant identifiers."""
import re
from app.services.chat_ui import chat_ui

from app.nlp.applicant_slots import PROMPTS

# Upgrade onboarding copy when restoring a chat saved by an older release.
SAVED_PROMPTS = {
    "What fictional applicant name should appear on the application?": PROMPTS["name"][1],
    "What ten-digit fictional phone number should we use for the demo?": PROMPTS["phone"][1],
    "What fictional street address should we use?": PROMPTS["address"][1],
    "What is your demo PAN?": "What is your PAN?",
}


def redact(text, state, *, show_name=False, show_pan=False):
    if not show_pan:
        text = re.sub(r"\b([a-z]{2})[a-z]{3}\d{4}([a-z])\b", r"\1*******\2", text, flags=re.I)
    text = re.sub(r"(?<!\d)(?:\+91[ -]?)?\d{10}(?!\d)", "[phone hidden]", text)
    for source in (state, state.get("profile") or {}):
        for field in ("phone", "address", "name"):
            if source.get(field) and not (show_name and field == "name"):
                text = re.sub(re.escape(source[field]), "[detail hidden]", text, flags=re.I)
    return text


def safe_history(history, state):
    result = []
    for message in history:
        content = indian_currency_text(message["content"])
        if message["role"] == "assistant":
            content = SAVED_PROMPTS.get(content, content)
            content = content.replace("These are demo estimates. Say apply to use these terms.",
                                      "Say “apply” when you’re ready to continue.")
        else:
            # Restore PAN in older masked transcripts for the authenticated owner.
            pan = state.get("pan")
            if pan:
                masked = pan[:2] + "*******" + pan[-1]
                content = re.sub(re.escape(masked), pan, content, flags=re.I)
        is_user = message["role"] == "user"
        turn = {"role": message["role"], "content": redact(content, state, show_name=is_user, show_pan=is_user)}
        if not is_user and message.get("repayment_cards"):
            turn["repayment_cards"] = message["repayment_cards"]
        result.append(turn)
    return result


def public_state(state):
    view = {key: state[key] for key in ("stage", "editing", "loan_amount", "tenure_months",
            "estimated_emi", "annual_rate", "decision", "comparison_months", "previous_trace",
            "previous_checks", "campaign", "channel", "target_emi", "budget_conflict", "previous_events") if key in state}
    view["quick_replies"] = []
    if state.get("stage") == "HUMAN_REVIEW" and not state.get("editing") and state.get("application_review"):
        view["application_review"] = state["application_review"]
    if state.get("stage") == "COUNTER_OFFER":
        view["monthly_income"] = state.get("monthly_income")
    if state.get("stage") == "CONSULTATION" and state.get("loan_amount"):
        tenure = state.get("tenure_months")
        if tenure:
            alternatives = [f"{n} months" for n in state.get("comparison_months", []) if n != tenure]
            view["quick_replies"] = (["Keep this EMI above budget", *alternatives, "Change loan amount"]
                                     if state.get("budget_conflict") else
                                     ["Start application", *alternatives, "Compare options"])
        elif state.get("comparison_months"):
            view["quick_replies"] = [f"{n} months" for n in state["comparison_months"]] + ["Help me decide"]
    if state.get("stage") == "COLLECT_TENURE" and state.get("comparison_months"):
        view["quick_replies"] = [f"{n} months" for n in state["comparison_months"]]
    view["ui"] = chat_ui(state)
    if state.get("pan"):
        view["masked_pan"] = redact(state["pan"], {})
    return view


def application_progress(state, decision=None):
    """Map workflow state to the user's four application milestones."""
    decision = decision or state.get("decision") or {}
    stage = state.get("stage") or decision.get("stage")
    status = (decision.get("result") or {}).get("status")
    if status == "SANCTIONED" or stage == "SANCTION":
        return {"stage": 3, "status": "Approved"}
    if stage == "CANCELLED" or status == "CANCELLED":
        return {"stage": 0, "status": "Closed"}
    if stage == "AWAITING_SALARY_SLIP" or status == "HOLD":
        return {"stage": 2, "status": "Salary slip required"}
    if status in ("FAILED", "INCOMPLETE") and decision.get("stage") == "KYC":
        return {"stage": 1, "status": "Verification stopped"}
    if stage in ("CREDIT", "SALES_REVIEW", "COUNTER_OFFER", "DONE", "REJECTED_LOW_SCORE"):
        return {"stage": 2, "status": "Review outcome" if status in ("REJECT", "FAILED", "ESCALATE") else "In progress"}
    if stage in ("KYC", "COLLECT_PHONE", "COLLECT_ADDRESS", "PROCESSING"):
        return {"stage": 1, "status": "In progress"}
    return {"stage": 0, "status": "In progress"}


def indian_currency_text(text):
    def convert(match):
        whole, dot, fraction = match[1].replace(",", "").partition(".")
        tail = whole[-3:]
        head = whole[:-3]
        groups = []
        while head:
            groups.insert(0, head[-2:])
            head = head[:-2]
        return "₹" + ",".join([*groups, tail]) + (dot + fraction if dot else "")
    return re.sub(r"₹([0-9][0-9,]*(?:\.[0-9]+)?)", convert, text)
