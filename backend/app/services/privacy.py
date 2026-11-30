"""Only the private workflow state contains applicant identifiers."""
import re


def redact(text, state):
    text = re.sub(r"\b([a-z]{2})[a-z]{3}\d{4}([a-z])\b", r"\1*******\2", text, flags=re.I)
    text = re.sub(r"(?<!\d)(?:\+91[ -]?)?\d{10}(?!\d)", "[phone hidden]", text)
    for source in (state, state.get("profile") or {}):
        for field in ("phone", "address", "name"):
            if source.get(field):
                text = re.sub(re.escape(source[field]), "[detail hidden]", text, flags=re.I)
    return text


def safe_history(history, state):
    return [{"role": m["role"], "content": redact(m["content"], state)} for m in history]


def public_state(state):
    return {key: state[key] for key in ("stage", "editing", "loan_amount", "tenure_months",
            "estimated_emi", "annual_rate", "decision", "comparison_months") if key in state}
