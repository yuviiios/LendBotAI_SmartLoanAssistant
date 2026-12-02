"""Read explicitly labelled applicant details before extracting monetary values."""
import re
from typing import TypedDict


class ApplicantSlots(TypedDict, total=False):
    name: str
    purpose: str
    phone: str
    address: str


PROMPTS = {
    "name": ("COLLECT_NAME", "What name should we put on your application?"),
    "purpose": ("COLLECT_PURPOSE", "What would you use the loan for?"),
    "phone": ("DRAFT_PHONE", "What’s your 10-digit phone number?"),
    "address": ("DRAFT_ADDRESS", "What’s your street address?"),
}
LABELS = {
    "name": r"(?:my name(?: is| to)?|name\s*(?:is|to|:)|call me|i am called)",
    "purpose": r"(?:purpose(?: is| to|:)|loan is for|need (?:it|the loan) for|it(?: is|’s|'s) for)",
    "phone": r"(?:(?:my )?(?:phone|mobile)(?: number)?(?: is| to|:)?)",
    "address": r"(?:(?:my )?address(?: is| to|:)?|i live at)",
}
LABEL = re.compile(r"\b(?:" + "|".join(f"(?P<{k}>{v})" for k, v in LABELS.items()) + r")\s*", re.I)
BOUNDARY = re.compile(r"(?:[,;.]\s*|\s+and\s+|\s+)(?=(?:my\s+)?(?:pan|salary|income|tenure|amount|i earn|i need|need|loan of|for \d)\b)|[;?]", re.I)
PURPOSE = re.compile(r"\bfor (?!\d|a loan\b)([a-z][a-z -]{1,55}?)(?=\s+for \d|\s+and\b|[,.;?]|$)", re.I)


def applicant_slots(message: str, pending: str | None) -> tuple[ApplicantSlots, str]:
    values = {}
    labels = list(LABEL.finditer(message))
    remainder = []
    pos = 0
    for i, label in enumerate(labels):
        end = labels[i + 1].start() if i + 1 < len(labels) else len(message)
        boundary = BOUNDARY.search(message, label.end(), end)
        end = boundary.start() if boundary else end
        raw = re.sub(r"(?:\s+and)?[\s,;.]+$", "", message[label.end():end]).strip()
        if raw:
            if label.lastgroup in values and values[label.lastgroup] != raw:
                raise ValueError("I heard two values for your " + label.lastgroup + ". Which should I use?")
            values[label.lastgroup] = raw
            remainder.append(message[pos:label.start()])
            pos = end
    remainder.append(message[pos:])
    terms = " ".join(remainder)
    if "purpose" not in values and (match := PURPOSE.search(terms)) and re.search(r"(?:\b(?:loan|borrow|need)\b|\d\s*(?:lakhs?|lacs?|k|l)\b)", terms, re.I):
        values["purpose"] = match[1].strip()
        terms = terms[:match.start()] + terms[match.end():]
    # A customer can answer the name and phone prompt in either order.
    if pending == "name" and "phone" not in values:
        phone = re.search(r"(?<!\d)(?:\+91[ -]?)?([0-9]{10})(?!\d)", values.get("name", terms))
        if phone:
            source = values.pop("name", terms)
            values["phone"] = phone[1]
            name = (source[:phone.start()] + " " + source[phone.end():]).strip(" ,;-")
            if name:
                values["name"] = name
            terms = ""
    if pending == "name" and "phone" in values and "name" not in values and terms.strip(" ,;-"):
        values["name"] = terms.strip(" ,;-")
        terms = ""
    if pending in PROMPTS and not values and not re.search(
            r"\?|^(?:yes|no|ok|resume|change|edit|compare|what|how|why|cancel|apply|keep current terms)\b|"
            r"\b(?:salary|income|pan|amount|tenure|months?|years?|loan|lakh)\b|[A-Z]{5}\d{4}[A-Z]", terms, re.I):
        values[pending] = terms.strip()
        terms = ""
    if "name" in values:
        values["name"] = re.sub(r"^(?:(?:mr|mrs|ms|miss|dr)\.?\s+)+", "", values["name"], flags=re.I).strip()
    if "name" in values and not re.fullmatch(r"[^\W\d_][^\W\d_ '’-]*(?:[ '’-][^\W\d_]+)*", values["name"]):
        raise ValueError("Please enter your full name using letters, spaces, apostrophes or hyphens. Titles such as Mr. and Dr. are optional.")
    if "phone" in values:
        values["phone"] = re.sub(r"[\s()-]", "", values["phone"]).removeprefix("+91")
        if not re.fullmatch(r"[0-9]{10}", values["phone"]):
            raise ValueError(PROMPTS["phone"][1])
    for key in ("name", "purpose", "address"):
        if key in values and not 2 <= len(values[key]) <= (60 if key == "name" else 120):
            raise ValueError(PROMPTS[key][1])
    if "address" in values and len(values["address"]) < 3:
        raise ValueError(PROMPTS["address"][1])
    return values, terms
