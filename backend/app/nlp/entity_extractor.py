"""
Named Entity Recognition for financial/loan domain.

Extracts: PAN numbers, monetary amounts (with Indian notation),
tenure/duration, and phone numbers.

Uses regex patterns enhanced with contextual rules — more robust
than the bare regex in chat_agent.py because it handles:
  - Multiple entities in one message
  - Indian currency notation (lakhs, crores, L, Cr, ₹)
  - Relative modifications ("make it 5 lakhs instead")
  - Duration expressions ("2 years", "36 months")
"""

import re
from decimal import Decimal
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class ExtractedEntities:
    pan: Optional[str] = None
    amount: Optional[float] = None
    income: Optional[float] = None
    tenure_months: Optional[int] = None
    phone: Optional[str] = None
    confirmation: Optional[bool] = None
    raw_matches: dict = field(default_factory=dict)


class EntityExtractor:
    PAN_PATTERN = re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b")

    MONEY = re.compile(
        r"(?<![\w.])(?:₹|rs\.?|inr)?\s*(-?\d[\d,]*(?:\.\d+)?)\s*"
        r"(crores?|cr|lakhs?|lacs?|l|k)?(?!\w)", re.I)
    MULTIPLIERS = {"c": 10000000, "l": 100000, "k": 1000}
    TENURE_PATTERNS = [
        (re.compile(r"(-?\d+(?:\.\d+)?)\s*(?:year|years|yr|yrs)\b", re.IGNORECASE), 12),
        (re.compile(r"(-?\d+(?:\.\d+)?)\s*(?:month|months|mo|mos)\b", re.IGNORECASE), 1),
    ]

    PHONE_PATTERN = re.compile(r"\b(?:\+91[\s-]?)?[6-9]\d{9}\b")

    CONFIRM_PATTERN = re.compile(
        r"\b(yes|yeah|yep|confirm|okay|ok|correct|proceed|sure|right|haan|ha)\b",
        re.IGNORECASE,
    )
    DENY_PATTERN = re.compile(
        r"\b(no|nope|nah|cancel|stop|wrong|incorrect|change|nahin)\b",
        re.IGNORECASE,
    )

    INCOME_CONTEXT = re.compile(
        r"(?:earn|income|salary|making|get paid|per month|monthly|pm)\b",
        re.IGNORECASE,
    )

    def extract(self, text: str, context_stage: str = "") -> ExtractedEntities:
        result = ExtractedEntities()
        clean_text = text.strip()

        # PAN
        pan_match = self.PAN_PATTERN.search(clean_text.upper())
        if pan_match:
            result.pan = pan_match.group()
            result.raw_matches["pan"] = pan_match.group()

        if len(set(self.PAN_PATTERN.findall(clean_text.upper()))) > 1:
            result.raw_matches["ambiguous"] = True

        # Remove identifiers and durations before looking for monetary values.
        terms = []
        remaining = self.PAN_PATTERN.sub(" ", clean_text.upper())
        for pattern, multiplier in self.TENURE_PATTERNS:
            terms.extend(Decimal(m[1]) * multiplier for m in pattern.finditer(remaining))
            remaining = pattern.sub(" ", remaining)
        if terms:
            if terms[0] != terms[0].to_integral_value():
                result.raw_matches["fractional_months"] = str(terms[0].normalize())
            else:
                result.tenure_months = int(terms[0])
            result.raw_matches["tenure_months"] = result.tenure_months
            if len(set(terms)) > 1:
                result.raw_matches["ambiguous"] = True
        remaining = self.PHONE_PATTERN.sub(" ", remaining)
        if context_stage == "collect_tenure" and remaining.strip().isdigit():
            result.tenure_months = int(remaining)
            result.raw_matches["tenure_months"] = result.tenure_months
            remaining = ""
        matches = list(self.MONEY.finditer(remaining))
        for i, m in enumerate(matches):
            before = remaining[matches[i-1].end() if i else 0:m.start()]
            after = remaining[m.end():matches[i+1].start() if i+1 < len(matches) else None]
            income = re.search(r"(?:salary|income|earn|making|get paid)\s*(?:is|to|of)?\s*$", before, re.I)
            suffix = re.match(r"\s*(?:salary|income|per month|monthly salary)\b(?!\s+(?:is|to|of))", after, re.I)
            explicit_amount = re.search(r"(?:amount|loan|borrow|need)\s*(?:is|to|of)?\s*$", before, re.I)
            field = "income" if income or suffix or (context_stage == "collect_income" and not explicit_amount and len(matches)==1) else "amount"
            value = float(m[1].rstrip(",").replace(",", "")) * self.MULTIPLIERS.get((m[2] or " ")[:1].lower(), 1)
            if getattr(result, field) not in (None, value):
                result.raw_matches["ambiguous"] = True
            setattr(result, field, value)
            result.raw_matches[field] = value

        # Phone
        phone_match = self.PHONE_PATTERN.search(clean_text)
        if phone_match:
            result.phone = phone_match.group()
            result.raw_matches["phone"] = phone_match.group()

        # Confirmation / Denial
        if self.CONFIRM_PATTERN.search(clean_text):
            result.confirmation = True
        elif self.DENY_PATTERN.search(clean_text):
            result.confirmation = False

        return result
