"""Small persistent dialogue state, independent of the application lifecycle."""
from dataclasses import dataclass
from typing import Literal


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
