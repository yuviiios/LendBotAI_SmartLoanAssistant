from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
from pydantic import ValidationError

from app.main import app
from app.services.conversation_planner import ConversationPlan, ConversationPlanner
from app.services.llm_service import LLMService


@pytest.fixture
def turn():
    client = TestClient(app)
    session_id = str(uuid4())

    def send(message):
        response = client.post("/api/chat", json={"session_id": session_id, "message": message})
        assert response.status_code == 200, response.text
        return response.json()
    return send


def test_budget_and_income_remain_distinct_and_recommendations_follow_budget(turn):
    quote = turn("I need 3 lakh for education, I can pay 12000 per month")
    cards = quote["repayment_cards"]
    assert cards and cards[0]["months"] == 30
    assert all(card["emi"] <= 12000 for card in cards)
    fee = turn("What are the processing fees?")
    assert "processing fee" in fee["reply"] and fee["repayment_cards"] == []
    turn("30 months")
    application = turn("Start application")
    assert application["state"]["stage"] == "COLLECT_INCOME"


def test_obligations_change_recommendations_and_income_is_preserved(turn):
    turn("I need 15 lakh")
    turn("My salary is 100000")
    quote = turn("I already pay 20000 in EMIs")
    assert quote["repayment_cards"][0]["months"] == 50
    assert all(card["emi"] <= 40000 for card in quote["repayment_cards"])
    assert "obligations" in quote["reply"]


def test_ambiguous_amount_can_be_resolved_without_typing_it_again(turn):
    turn("need loan for car")
    assert "Do you mean" in turn("45k")["reply"]
    turn("salary")
    quote = turn("2 lakh")
    assert quote["state"]["loan_amount"] == 200000
    assert all(card["emi"] <= 22500 for card in quote["repayment_cards"])


def test_hypothetical_tenure_selection_and_undo_are_distinct(turn):
    turn("I need 2 lakh")
    turn("24 months")
    hypothetical = turn("What about 30 months?")
    assert hypothetical["state"]["tenure_months"] == 24
    assert [card["months"] for card in hypothetical["repayment_cards"]] == [30]
    selected = turn("yes")
    assert selected["state"]["tenure_months"] == 30
    assert selected["state"]["stage"] == "CONSULTATION"
    turn("Make it 1.5 lakh instead, keep the tenure")
    restored = turn("Can we go back to the previous amount?")
    assert restored["state"]["loan_amount"] == 200000
    assert restored["state"]["tenure_months"] == 30


def test_selecting_lowest_interest_uses_current_quote_not_an_old_draft(turn):
    turn("I need 2 lakh")
    comparison = turn("What if I borrow 3 lakh for 24 or 36 months?")
    assert len(comparison["repayment_cards"]) == 2
    quote = turn("lowest interest")
    assert quote["state"]["loan_amount"] == 300000
    assert quote["state"]["tenure_months"] == 24


def test_selecting_displayed_tenure_uses_hypothetical_amount(turn):
    turn("I need 2 lakh")
    turn("24 months")
    turn("What if I borrow 3 lakh for 36 months?")
    result = turn("36 months")
    assert (result["state"]["loan_amount"], result["state"]["tenure_months"]) == (300000, 36)


def test_mixed_update_and_fee_answer_preserves_draft(turn):
    turn("I need 2 lakh")
    turn("24 months")
    result = turn("Change amount to 3 lakh and what are the fees?")
    assert result["state"]["loan_amount"] == 300000
    assert "processing fee" in result["reply"]
    assert result["state"]["tenure_months"] == 24


def test_followup_interest_difference_uses_previous_quote_and_verified_numbers(turn):
    turn("I need 3 lakh")
    turn("What about 30 months?")
    quote = turn("How much extra interest would I pay compared with 24 months?")
    assert [card["months"] for card in quote["repayment_cards"]] == [24, 30]
    short, long = quote["repayment_cards"]
    difference = long["interest"] - short["interest"]
    assert f"₹{difference:,.2f}" in quote["reply"]
    assert "increases total interest" in quote["reply"]


def test_multi_intent_correction_and_prepayment_question(turn):
    turn("I need 5 lakh")
    turn("24 months")
    reply = turn("Make it 3 lakh instead and tell me whether I can close it early")
    assert reply["state"]["loan_amount"] == 300000
    assert reply["state"]["tenure_months"] == 24
    assert "Allowed after" in reply["reply"]
    fees = turn("What are the processing fees?")
    assert "3,000.00" in fees["reply"] and "6,000.00" in fees["reply"]
    assert fees["repayment_cards"] == []


def test_function_tool_is_validated_and_automatic_execution_disabled():
    service = LLMService(api_key="test-key", model="test-model")
    captured = {}

    def generate_content(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(function_calls=[SimpleNamespace(
            name="plan_lending_turn", args={"intent": "recommend", "confidence": 0.98})],
            usage_metadata=None)

    service.client = SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
    result = service.plan_tool(system_prompt="Plan", user_message="Help decide", schema=ConversationPlan)
    assert result.intent == "recommend"
    assert captured["config"].automatic_function_calling.disable is True
    assert captured["config"].tool_config.function_calling_config.allowed_function_names == ["plan_lending_turn"]
    with pytest.raises(ValidationError):
        ConversationPlan.model_validate({"intent": "submit_application", "confidence": 1})


def test_planner_fails_closed_and_skips_identity_turns():
    def fail(**kwargs):
        raise RuntimeError("provider unavailable")

    planner = ConversationPlanner(SimpleNamespace(configured=True, plan_tool=fail))
    assert planner.plan("Help me decide", {}, []) is None

    def unexpected(**kwargs):
        pytest.fail("Sensitive turn was sent to Gemini")

    planner = ConversationPlanner(SimpleNamespace(configured=True, plan_tool=unexpected))
    assert planner.plan("my PAN is ABCDE1234F", {}, []) is None


@pytest.mark.asyncio
async def test_gemini_plan_routes_an_unfamiliar_request_to_repayment_tool():
    from app.agents.chat_agent import ChatAgent
    from app.dependencies import get_master_agent

    def plan_tool(**kwargs):
        return ConversationPlan(intent="recommend", confidence=0.96)

    llm = SimpleNamespace(configured=True, plan_tool=plan_tool)
    agent = ChatAgent(get_master_agent(), llm)
    state = {"stage": "CONSULTATION", "loan_amount": 300000, "target_emi": 12000}
    result = await agent.handle_message("Find the sensible duration for me", state)
    assert result["repayment_cards"][0]["months"] == 30
    assert state["dialogue"]["last_plan"]["source"] == "gemini"
    assert state["stage"] == "CONSULTATION"
    assert "human_confirmed" not in state


def test_pending_budget_survives_an_information_question(turn):
    turn("I need 3 lakh")
    turn("Help me decide")
    assert turn("What are the processing fees?")["repayment_cards"] == []
    result = turn("12000")
    assert result["repayment_cards"][0]["months"] == 30


def test_ui_actions_follow_quote_budget_and_application_state(turn):
    first = turn("I need 3 lakh")
    ui = first["state"]["ui"]
    assert ui["repayment_choices"]["months"] == [card["months"] for card in first["repayment_cards"]]
    assert [action["label"] for action in ui["actions"]] == ["Help me decide", "Enter custom tenure"]
    help_reply = turn("Help me decide")
    assert help_reply["state"]["ui"]["input"] == "affordability"
    assert help_reply["repayment_cards"] == []
    assert all(action["label"] != "Help me decide" for action in help_reply["state"]["ui"]["actions"])
    quote = turn("EMI budget 12000")
    assert quote["state"]["ui"]["input"] is None
    assert quote["repayment_cards"][0]["months"] == 30
    selected = turn("30 months")
    assert selected["state"]["tenure_months"] == 30
    assert selected["repayment_cards"] == []
    assert selected["state"]["ui"]["repayment_choices"] is None
    assert "11,909.51" in selected["reply"]
    assert any(action.get("message") == "Start application" for action in selected["state"]["ui"]["actions"])
    application = turn("Start application")
    assert application["state"]["ui"]["actions"] == []
    assert application["state"]["ui"]["input"] is None


def test_help_with_unchanged_known_income_reuses_existing_options(turn):
    turn("My salary is 100000")
    first = turn("I need 15 lakh")
    help_reply = turn("Help me decide")
    assert help_reply["repayment_cards"] == []
    assert help_reply["state"]["ui"]["repayment_choices"] == first["state"]["ui"]["repayment_choices"]
    assert "shortest available" in help_reply["reply"]


@pytest.mark.asyncio
async def test_structured_ui_controls_do_not_depend_on_model_classification():
    from app.agents.chat_agent import ChatAgent
    from app.dependencies import get_master_agent

    def unexpected(**kwargs):
        pytest.fail("A structured UI choice was sent to the model planner")

    agent = ChatAgent(get_master_agent(), SimpleNamespace(configured=True, plan_tool=unexpected))
    state = {"stage": "CONSULTATION", "loan_amount": 300000, "dialogue": {"pending": "budget"}}
    quote = await agent.handle_message("EMI budget 12000", state)
    assert quote["repayment_cards"][0]["months"] == 30
    selected = await agent.handle_message("30 months", state)
    assert selected["state"]["tenure_months"] == 30
    assert selected["repayment_cards"] == []


def test_hinglish_budget_is_an_advisory_constraint(turn):
    turn("I need 2 lakh")
    result = turn("EMI 8k se kam rakhna")
    assert result["state"]["loan_amount"] == 200000
    assert all(card["emi"] <= 8000 for card in result["repayment_cards"])


def test_undo_restores_the_entire_last_financial_revision(turn):
    turn("I need 2 lakh")
    turn("24 months")
    changed = turn("Change amount to 3 lakh and tenure to 36 months")
    assert (changed["state"]["loan_amount"], changed["state"]["tenure_months"]) == (300000, 36)
    undone = turn("Undo my last change")
    assert (undone["state"]["loan_amount"], undone["state"]["tenure_months"]) == (200000, 24)


@pytest.mark.asyncio
async def test_confirmation_is_bound_to_the_terms_shown_for_review():
    from app.agents.chat_agent import ChatAgent
    from app.dependencies import get_master_agent

    agent = ChatAgent(get_master_agent(), SimpleNamespace(configured=False))
    state = {"stage": "HUMAN_REVIEW", "pan": "ABCDE1234F", "monthly_income": 60000,
             "loan_amount": 100000, "tenure_months": 24}
    agent._show_review_summary(state, [])
    state["loan_amount"] = 150000
    result = await agent.handle_message("yes", state)
    assert "Application Summary" in result["reply"]
    assert not state.get("human_confirmed")
    await agent.handle_message("yes", state)
    assert state["human_confirmed"]
    state["loan_amount"] = 160000
    state["stage"] = "PROCESSING"
    result = await agent.handle_message("", state)
    assert result["state"]["stage"] == "HUMAN_REVIEW"
    assert "application_id" not in state


@pytest.mark.asyncio
async def test_product_question_is_answered_without_advancing_document_hold():
    from app.agents.chat_agent import ChatAgent
    from app.dependencies import get_master_agent

    agent = ChatAgent(get_master_agent(), SimpleNamespace(configured=False))
    state = {"stage": "AWAITING_SALARY_SLIP", "decision": {"result": {"status": "HOLD"}}}
    response = await agent.handle_message("Can I close the loan early?", state)
    assert "Allowed after" in response["reply"]
    assert "salary slip" in response["reply"]
    assert state["stage"] == "AWAITING_SALARY_SLIP"


def test_rate_and_budget_in_one_conversation_use_a_single_quote_set(turn, monkeypatch):
    from app.dependencies import get_llm_service

    # The model must not rewrite a completed product answer or a quote.
    def broken_rewrite(**kwargs):
        pytest.fail("The verified reply was sent to the model a second time")

    monkeypatch.setattr(get_llm_service(), "generate_natural_reply", broken_rewrite)
    rate = turn("What is the interest rate?")
    assert rate["reply"] == "The annual interest rate is 14% p.a."
    result = turn("I need 1 lakh for education. Can I keep the EMI under 5000?")
    assert result["state"]["loan_amount"] == 100000
    assert result["reply"].count("?") == 1
    assert result["reply"].count("5,000") == 1
    assert [card["months"] for card in result["repayment_cards"]] == [23, 42, 60]
    assert result["repayment_cards"][0]["emi"] == 4982.38
    assert all(card["emi"] < 5000 for card in result["repayment_cards"])
    assert result["state"]["ui"]["repayment_choices"]["months"] == [23, 42, 60]


def test_rate_negotiation_explains_tradeoff_without_changing_draft(turn):
    turn("I need 1 lakh")
    turn("24 months")
    reply = turn("Can you lower the interest rate?")
    assert "fixed at 14%" in reply["reply"]
    assert "saves" in reply["reply"]
    assert reply["state"]["tenure_months"] == 24
    assert reply["state"]["loan_amount"] == 100000
