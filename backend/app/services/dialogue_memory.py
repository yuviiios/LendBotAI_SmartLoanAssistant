"""Small persistent dialogue state, independent of the application lifecycle."""
from dataclasses import dataclass
from hashlib import sha256
import json
from typing import Literal

FINANCIAL_FIELDS = ("loan_amount", "tenure_months", "monthly_income")


@dataclass
class DialogueMemory:
    state: dict

    def __post_init__(self):
        data = self.state.setdefault("dialogue", {})
        # Sessions from before dialogue memory used two independent transient flags.
        if self.state.pop("awaiting_budget", False):
            data.setdefault("pending", "budget")
        if self.state.pop("awaiting_application_intent", False):
            data.setdefault("pending", "application")

    @property
    def pending(self):
        return self.state["dialogue"].get("pending")

    def ask(self, pending: Literal["budget", "application", "clarify_amount", "quote"] | None):
        self.state["dialogue"]["pending"] = pending
        if pending != "clarify_amount":
            self.state["dialogue"].pop("ambiguous_amount", None)

    def remember_amount(self, value):
        self.ask("clarify_amount")
        self.state["dialogue"]["ambiguous_amount"] = value

    @property
    def ambiguous_amount(self):
        return self.state["dialogue"].get("ambiguous_amount")

    def remember_quotes(self, amount, months):
        self.state["comparison_amount"] = amount
        self.state["comparison_months"] = list(months)

    def clear_quotes(self):
        self.state.pop("comparison_amount", None)
        self.state.pop("comparison_months", None)

    def record_revision(self, updates):
        before = {key: self.state[key] for key in FINANCIAL_FIELDS
                  if key in self.state and key in updates and self.state[key] != updates[key]}
        if before:
            revisions = self.state["dialogue"].setdefault("revisions", [])
            revisions.append(before)
            del revisions[:-10]

    def last_revision(self):
        revisions = self.state["dialogue"].get("revisions", [])
        return revisions[-1].copy() if revisions else {}

    def consume_revision(self):
        self.state["dialogue"]["revisions"].pop()

    def terms_signature(self):
        # KYC contact details may be collected after confirming the displayed loan terms.
        keys = (*FINANCIAL_FIELDS, "pan", "purpose", "annual_rate")
        if self.state.get("target_emi") is not None:
            keys += ("target_emi", "budget_override")
        payload = {key: self.state.get(key) for key in keys}
        return sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()

    def review_shown(self):
        self.state["dialogue"]["review_signature"] = self.terms_signature()
        self.clear_confirmation()

    def confirm_review(self):
        if self.state["dialogue"].get("review_signature") != self.terms_signature():
            return False
        self.state["dialogue"]["confirmed_signature"] = self.terms_signature()
        self.state["human_confirmed"] = True
        return True

    def confirmed(self):
        if not self.state.get("human_confirmed"):
            return False
        signature = self.state["dialogue"].get("confirmed_signature")
        # Preserve confirmations from saved chats before signatures were introduced.
        return signature is None or signature == self.terms_signature()

    def clear_confirmation(self):
        self.state.pop("human_confirmed", None)
        self.state["dialogue"].pop("confirmed_signature", None)
