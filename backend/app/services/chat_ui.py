"""Derive available chat controls from the validated conversation state."""


def chat_ui(state):
    stage = state.get("stage")
    pending = (state.get("dialogue") or {}).get("pending")
    actions = []
    choices = None
    input_kind = None

    def message(label, text=None):
        actions.append({"kind": "message", "label": label, "message": text or label})

    if stage in ("CONSULTATION", "COLLECT_TENURE"):
        if state.get("comparison_months"):
            amount = state.get("comparison_amount") or state.get("loan_amount")
            if amount:
                choices = {"amount": amount, "months": state["comparison_months"]}
        if state.get("budget_conflict"):
            message("Keep this EMI above budget")
            message("Change loan amount", "Loan amount")
        elif pending == "clarify_amount":
            message("Loan amount")
            message("Monthly income")
            message("EMI budget")
        elif pending == "budget":
            input_kind = "affordability"
        elif stage == "CONSULTATION" and state.get("tenure_months"):
            message("Start application")
            message("Compare options")
        elif stage == "CONSULTATION" and state.get("loan_amount"):
            message("Help me decide")
        if choices or state.get("loan_amount"):
            actions.append({"kind": "input", "label": "Enter custom tenure", "input": "tenure"})

    return {"repayment_choices": choices, "actions": actions, "input": input_kind}
