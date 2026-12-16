"""Choose repayment terms from product limits and the customer's budget."""
from dataclasses import dataclass


@dataclass(frozen=True)
class RepaymentPlan:
    months: tuple[int, ...]
    shortest_affordable: int | None
    budget: float | None


def recommend_terms(*, amount, rules, calculate_emi, target_emi=None, income=None,
                    existing_obligations=0, preferred_months=None):
    minimum, maximum = rules["min_tenure"], rules["max_tenure"]
    if target_emi is not None and target_emi <= 0:
        raise ValueError("The monthly payment budget must be positive.")
    if existing_obligations < 0:
        raise ValueError("Existing obligations cannot be negative.")
    available_income = max(0, income - existing_obligations) if income is not None else None
    income_budget = available_income / 2 if available_income is not None else None
    limits = [value for value in (target_emi, income_budget) if value is not None]
    ceiling = min(limits) if limits else None
    if ceiling is None:
        terms = (minimum, round((minimum + maximum) / 2), maximum)
        return RepaymentPlan(tuple(sorted(set(terms))), None, None)
    affordable = [month for month in range(minimum, maximum + 1)
                  if calculate_emi(amount, rules["interest_rate"], month) <= ceiling]
    if not affordable:
        return RepaymentPlan((maximum,), None, ceiling)
    first = affordable[0]
    middle = preferred_months if preferred_months in affordable else round((first + maximum) / 2)
    return RepaymentPlan(tuple(sorted({first, middle, maximum})), first, ceiling)
