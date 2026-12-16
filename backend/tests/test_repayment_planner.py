import pytest

from app.agents.credit_agent import CreditAgent
from app.services.repayment_planner import recommend_terms


RULES = {"min_tenure": 6, "max_tenure": 60, "interest_rate": 14}


def plan(**kwargs):
    return recommend_terms(amount=1500000, rules=RULES,
                           calculate_emi=CreditAgent(None).calculate_emi, **kwargs)


def test_budget_finds_shortest_affordable_term_and_extremes():
    result = plan(target_emi=40000)
    assert result.shortest_affordable == 50
    assert result.months == (50, 55, 60)


def test_lower_of_explicit_budget_and_remaining_income_limits_choices():
    result = plan(target_emi=45000, income=100000, existing_obligations=20000)
    assert result.budget == 40000
    assert result.shortest_affordable == 50


def test_unaffordable_budget_returns_longest_term_without_claiming_it_fits():
    result = plan(target_emi=10000)
    assert result.months == (60,)
    assert result.shortest_affordable is None


def test_preference_is_included_only_if_affordable():
    assert plan(target_emi=40000, preferred_months=52).months == (50, 52, 60)
    assert plan(target_emi=40000, preferred_months=20).months == (50, 55, 60)


@pytest.mark.parametrize("budget,obligations", [(0, 0), (-1, 0), (10000, -1)])
def test_invalid_inputs_are_rejected(budget, obligations):
    with pytest.raises(ValueError):
        plan(target_emi=budget, existing_obligations=obligations)
