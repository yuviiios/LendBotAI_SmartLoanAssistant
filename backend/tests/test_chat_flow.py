"""Integration tests for the full chat flow with session memory + human-in-the-loop."""

import pytest
from unittest.mock import MagicMock

from app.agents.chat_agent import ChatAgent, validate_chat_state
from app.dependencies import get_master_agent


def test_chat_state_rejects_unknown_workflow_stage():
    assert validate_chat_state({"stage": "CONSULTATION"})["stage"] == "CONSULTATION"
    with pytest.raises(ValueError, match="Unknown chat stage: NOT_A_STAGE"):
        validate_chat_state({"stage": "NOT_A_STAGE"})


@pytest.mark.asyncio
async def test_short_purpose_answer_reaches_sales_discovery():
    master = MagicMock()
    master.sales_agent.discovery_focus.return_value = "wedding"
    master.sales_agent.comparison_intro.return_value = "For a wedding budget, leave room for costs beyond the EMI. "
    master.sales_agent.supported_products = {"personal_loan": {"interest_rate": 14,
        "processing_fee": "1-2%", "fee_min_pct": 1, "fee_max_pct": 2, "min_tenure": 6, "max_tenure": 60}}
    master.credit_agent.calculate_emi.return_value = 14300
    master.validate_loan_params.return_value = {"status": "VALID"}
    chat = ChatAgent(master, MagicMock())
    state = {"stage": "CONSULTATION", "loan_amount": 300000, "discovery_asked": True}
    result = await chat.handle_message("wedding", state, [])
    assert state["purpose"] == "wedding"
    assert "For a wedding budget" in result["reply"]


@pytest.mark.asyncio
async def test_low_score_followup_explains_options_without_repeating_rejection():
    master = MagicMock()
    chat = ChatAgent(master, MagicMock())
    decision = {"stage": "CREDIT", "result": {"status": "REJECT", "reason_code": "LOW_SCORE",
        "reason": "Credit score below 700."}}
    state = {"stage": "DONE", "decision": decision}
    result = await chat.handle_message("what should I do now?", state, [])
    assert "changing the amount" in result["reply"]
    assert result["state"]["decision"] is decision


@pytest.fixture
def mock_llm():
    llm = MagicMock()
    llm.chat.side_effect = lambda system_prompt, user_message: user_message.split(": ")[-1]
    return llm


@pytest.fixture
def chat_agent(mock_llm):
    return ChatAgent(master_agent=get_master_agent(), llm_service=mock_llm)


class TestFullFlow:
    @pytest.mark.asyncio
    async def test_happy_path_with_human_review(self, chat_agent):
        state = {}
        history = []

        # Step 1: Greeting
        result = await chat_agent.handle_message("hello", state, history)
        assert "borrow" in result["reply"] and "PAN" not in result["reply"]
        state = result["state"]
        history.append({"role": "user", "content": "hello"})
        history.append({"role": "assistant", "content": result["reply"]})

        # Step 2: Provide PAN
        result = await chat_agent.handle_message("my pan is ABCDE1234F", state, history)
        assert result["state"]["pan"] == "ABCDE1234F"
        assert result["state"]["stage"] == "COLLECT_INCOME"
        state = result["state"]

        # Step 3: Provide income
        result = await chat_agent.handle_message("I earn 50000 per month", state, history)
        assert result["state"]["monthly_income"] == 50000
        assert result["state"]["stage"] == "COLLECT_LOAN"
        state = result["state"]

        # Step 4: Provide loan amount — use an amount within the seeded offer
        result = await chat_agent.handle_message("I need 80000", state, history)
        assert result["state"]["loan_amount"] == 80000
        assert result["state"]["stage"] == "COLLECT_TENURE"
        state = result["state"]

        # Step 5: Provide tenure
        result = await chat_agent.handle_message("24 months", state, history)
        assert result["state"]["tenure_months"] == 24
        assert result["state"]["stage"] == "HUMAN_REVIEW"
        assert "Application Summary" in result["reply"]
        state = result["state"]

        # Step 6: Human confirms
        result = await chat_agent.handle_message("yes", state, history)
        assert result["state"]["stage"] == "COLLECT_PHONE"
        result = await chat_agent.handle_message("0000000001", result["state"], history)
        result = await chat_agent.handle_message("11 Demo Lane", result["state"], history)
        assert result["state"]["stage"] == "DONE"
        assert result["state"]["human_confirmed"] is True

    @pytest.mark.asyncio
    async def test_human_denies_stays_in_review(self, chat_agent):
        state = {
            "pan": "ABCDE1234F",
            "monthly_income": 50000,
            "loan_amount": 500000,
            "tenure_months": 24,
            "stage": "HUMAN_REVIEW",
        }
        history = []

        # User says no at review — stays in HUMAN_REVIEW for modification
        result = await chat_agent.handle_message("no", state, history)
        assert result["state"]["stage"] == "HUMAN_REVIEW"
        assert "change" in result["reply"].lower()

    @pytest.mark.asyncio
    async def test_modify_at_review_stage(self, chat_agent):
        state = {
            "pan": "ABCDE1234F",
            "monthly_income": 50000,
            "loan_amount": 500000,
            "tenure_months": 24,
            "stage": "HUMAN_REVIEW",
        }
        history = []

        # User modifies amount at review
        result = await chat_agent.handle_message("change it to 3 lakhs", state, history)
        assert result["state"]["loan_amount"] == 300000
        assert result["state"]["stage"] == "HUMAN_REVIEW"
        assert "Application Summary" in result["reply"]

    @pytest.mark.asyncio
    async def test_question_during_flow(self, chat_agent):
        state = {"stage": "COLLECT_INCOME", "pan": "ABCDE1234F"}
        history = []

        result = await chat_agent.handle_message("what is the interest rate?", state, history)
        # Should answer question and stay in same stage
        assert result["state"]["stage"] == "COLLECT_INCOME"

    @pytest.mark.asyncio
    async def test_frustration_handling(self, chat_agent):
        state = {"stage": "COLLECT_LOAN", "pan": "ABCDE1234F", "monthly_income": 50000}
        history = []

        result = await chat_agent.handle_message("this is taking too long", state, history)
        assert "frustrating" in result["reply"].lower() or "help" in result["reply"].lower()
        assert result["state"]["stage"] == "COLLECT_LOAN"

    @pytest.mark.asyncio
    async def test_processing_requires_human_confirmation(self, chat_agent):
        state = {
            "pan": "ABCDE1234F",
            "monthly_income": 50000,
            "loan_amount": 80000,
            "tenure_months": 24,
            "stage": "PROCESSING",
            # No human_confirmed flag → must bounce back
        }
        history = []

        # Should bounce back to review
        result = await chat_agent.handle_message("", state, history)
        assert result["state"]["stage"] == "HUMAN_REVIEW"
        assert "Application Summary" in result["reply"]

    @pytest.mark.asyncio
    async def test_tenure_in_years(self, chat_agent):
        state = {
            "pan": "ABCDE1234F",
            "monthly_income": 50000,
            "loan_amount": 500000,
            "stage": "COLLECT_TENURE",
        }
        history = []

        result = await chat_agent.handle_message("2 years", state, history)
        assert result["state"]["tenure_months"] == 24
        assert result["state"]["stage"] == "HUMAN_REVIEW"

    @pytest.mark.asyncio
    async def test_review_shows_masked_pan(self, chat_agent):
        """Test _show_review_summary directly for masked PAN."""
        state = {
            "pan": "ABCDE1234F",
            "monthly_income": 50000,
            "loan_amount": 500000,
            "tenure_months": 24,
            "stage": "HUMAN_REVIEW",
        }

        result = chat_agent._show_review_summary(state, [])
        assert "ABCDE1234F" not in result["reply"]
        assert "AB" in result["reply"]
        assert "F" in result["reply"]
        assert "Application Summary" in result["reply"]


class TestConversationMemory:
    @pytest.mark.asyncio
    async def test_provider_only_selects_safe_topics(self, chat_agent, mock_llm):
        state = {"stage": "COLLECT_INCOME", "pan": "ABCDE1234F"}
        for output in ("your loan is approved", '{"topic":"rate","confidence":0.2}', None):
            mock_llm.chat.side_effect = None
            mock_llm.chat.return_value = output
            result = await chat_agent.handle_message("what can you explain?", state)
            assert "Which would help" in result["reply"]
            assert state["stage"] == "COLLECT_INCOME"

    @pytest.mark.asyncio
    async def test_edit_after_rejecting_summary(self, chat_agent):
        state = {}
        for message in ("Need 2 lakh", "ABCDE1234F", "23k", "12 months", "No", "Tenure"):
            result = await chat_agent.handle_message(message, state)
        assert "12 months" in result["reply"]
        result = await chat_agent.handle_message("24", state)
        assert "estimated EMI" in result["reply"]
        assert (state["pan"], state["loan_amount"], state["monthly_income"], state["tenure_months"]) == (
            "ABCDE1234F", 200000, 23000, 24)
        assert state["stage"] == "HUMAN_REVIEW"

    @pytest.mark.asyncio
    async def test_multi_field_atomic_edits(self, chat_agent):
        state = {}
        await chat_agent.handle_message("ABCDE1234F, salary is 23k and need 2L for 2 years", state)
        assert state["stage"] == "HUMAN_REVIEW"
        await chat_agent.handle_message("change amount to 200k and tenure to 61 months", state)
        assert state["tenure_months"] == 24
        await chat_agent.handle_message("change amount to 300k and tenure to 12 months", state)
        assert (state["loan_amount"], state["tenure_months"]) == (300000, 12)
        await chat_agent.handle_message("tenure", state)
        await chat_agent.handle_message("the previous one", state)
        assert state["tenure_months"] == 24

    @pytest.mark.asyncio
    async def test_explore_then_apply(self, chat_agent):
        state = {}
        result = await chat_agent.handle_message("My salary is 23k. Can I afford a 2 lakh loan?", state)
        assert "PAN" not in result["reply"] and "stated income" in result["reply"]
        await chat_agent.handle_message("apply", state)
        assert (state["loan_amount"], state["monthly_income"]) == (200000, 23000)

    @pytest.mark.asyncio
    async def test_midflow_correction_and_restart(self, chat_agent):
        state = {}
        for msg in ("Need 2 lakh", "ABCDE1234F", "change amount to 3 lakh"):
            await chat_agent.handle_message(msg, state)
        assert state["stage"] == "COLLECT_INCOME"
        assert state["loan_amount"] == 300000
        await chat_agent.handle_message("23k salary", state)
        for invalid in ("-12 months", "1.5 months", "12 or 24 months"):
            before = state.copy()
            await chat_agent.handle_message(invalid, state)
            assert state["stage"] == before["stage"] == "COLLECT_TENURE"
        await chat_agent.handle_message("12 months", state)
        await chat_agent.handle_message("yes", state)
        await chat_agent.handle_message("change tenure to 24 months", state)
        assert state["stage"] == "HUMAN_REVIEW" and not state.get("human_confirmed")
        await chat_agent.handle_message("cancel", state)
        assert state["stage"] == "CANCELLED"
        await chat_agent.handle_message("start again", state)
        assert state["stage"] == "CONSULTATION" and "loan_amount" not in state

    @pytest.mark.asyncio
    async def test_question_interrupts_edit_and_previous_value_is_restored(self, chat_agent):
        state = {}
        for msg in ("ABCDE1234F salary 23k need 200k for 12 months", "change tenure", "24", "tenure",
                    "what is the processing fee?", "the previous one"):
            result = await chat_agent.handle_message(msg, state)
        assert state["tenure_months"] == 12
        assert "Application Summary" in result["reply"]

    @pytest.mark.asyncio
    async def test_compare_two_tenures_keeps_selected_terms(self, chat_agent):
        state = {}
        await chat_agent.handle_message("ABCDE1234F salary 23k need 2L for 36 months", state)
        result = await chat_agent.handle_message("compare 12 and 24 months", state)
        assert "12 months at" in result["reply"] and "24 months at" in result["reply"]
        assert state["tenure_months"] == 36

@pytest.mark.asyncio
async def test_review_question_cannot_be_rewritten_as_consent(chat_agent):
    chat_agent.llm_service.configured = True
    chat_agent.llm_service.chat_json.return_value.message = "yes"
    chat_agent.llm_service.chat_json.return_value.action = "continue"
    state = {"stage": "HUMAN_REVIEW", "pan": "ABCDE1234F", "monthly_income": 60000,
             "loan_amount": 100000, "tenure_months": 24}
    await chat_agent.handle_message("What are the fees?", state, [])
    assert state["stage"] == "HUMAN_REVIEW"
    assert not state.get("human_confirmed")


@pytest.mark.asyncio
async def test_polite_cancellation_ends_draft(chat_agent):
    state = {"stage": "CONSULTATION", "loan_amount": 100000}
    result = await chat_agent.handle_message("Please cancel my application.", state, [])
    assert result["state"] == {"stage": "CANCELLED"}

@pytest.mark.parametrize("name", ["Mr. Raj Manohar Sashtri", "My name is Mr. Raj Manohar Sashtri", "Dr. Raj Manohar Sashtri"])
def test_honorific_name_input(name):
    from app.nlp.applicant_slots import applicant_slots
    details, _ = applicant_slots(name, "name")
    assert details["name"] == "Raj Manohar Sashtri"


def test_indian_currency_in_chat():
    from app.services.privacy import indian_currency_text
    assert indian_currency_text("₹1,786,079.28 and ₹1,550,000") == "₹17,86,079.28 and ₹15,50,000"


@pytest.mark.asyncio
async def test_compare_keeps_custom_tenure_and_offers_longer_terms(chat_agent):
    state = {"stage": "HUMAN_REVIEW", "pan": "ABCDE1234F", "monthly_income": 88950,
             "loan_amount": 1550000, "tenure_months": 38}
    result = await chat_agent.handle_message("Compare options", state, [])
    for term in (38, 48, 60):
        assert f"{term} months at" in result["reply"]
    assert state["tenure_months"] == 38
