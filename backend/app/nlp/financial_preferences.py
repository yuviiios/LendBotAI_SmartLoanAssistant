"""Extract advisory inputs separately from the loan principal and stated income."""
import re
from dataclasses import dataclass

from app.nlp.entity_extractor import EntityExtractor

MONEY = r"(?:₹|rs\.?|inr)?\s*(\d[\d,]*(?:\.\d+)?)\s*(lakhs?|lacs?|l|k)?\b"
BUDGET_PATTERNS = (
    r"(?:emi|monthly payment|monthly instalment|budget)\s*(?:is|under|below|of|around|up to|less than)\s*" + MONEY,
    r"(?:can i pay|want to pay|would like to pay|can afford|can pay|comfortable paying|budget)\s*" + MONEY + r"(?:\s*(?:per month|monthly))?",
    r"(?:emi|monthly payment)\s*" + MONEY + r"\s*(?:se kam|tak|maximum)",
)
OBLIGATION_PATTERNS = (
    r"(?:existing|other|current)\s+(?:monthly\s+)?(?:emi[s]?|obligations|debt payments)\s*(?:is|are|of)?\s*" + MONEY,
    r"(?:already pay|currently pay|paying)\s*" + MONEY + r"\s*(?:in|on|for)?\s*(?:emi[s]?|existing loans|debt)",
)


@dataclass(frozen=True)
class AdvisoryInputs:
    terms: str
    target_emi: float | None = None
    existing_obligations: float | None = None


def money_value(match):
    multiplier = EntityExtractor.MULTIPLIERS.get((match[2] or "")[:1].lower(), 1)
    return float(match[1].rstrip(",").replace(",", "")) * multiplier


def extract_advisory_inputs(message, pending=None):
    terms = message
    values = {}
    for field, patterns in (("existing_obligations", OBLIGATION_PATTERNS), ("target_emi", BUDGET_PATTERNS)):
        for pattern in patterns:
            match = re.search(pattern, terms, re.I)
            if match:
                values[field] = money_value(match)
                terms = terms[:match.start()] + " " + terms[match.end():]
                break
    if pending == "budget" and "target_emi" not in values:
        match = re.fullmatch(MONEY, terms.strip(), re.I)
        if match:
            values["target_emi"] = money_value(match)
            terms = ""
    return AdvisoryInputs(terms=terms, **values)
