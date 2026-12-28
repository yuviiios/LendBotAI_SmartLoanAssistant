import os
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from app.services.llm_service import LLMService


class Result(BaseModel):
    intent: str


class FakeModels:
    def __init__(self):
        self.request = None

    def generate_content(self, **kwargs):
        self.request = kwargs
        return SimpleNamespace(
            text='{"intent":"apply"}',
            usage_metadata=SimpleNamespace(
                prompt_token_count=12,
                candidates_token_count=4,
                total_token_count=16,
            ),
        )


def test_structured_gemini_request_uses_schema_and_configured_model():
    service = LLMService(api_key="test-key", model="gemini-test")
    models = FakeModels()
    service.client = SimpleNamespace(models=models)

    result = service.chat_json(
        workflow="test_planner",
        system_prompt="Classify the request.",
        user_message="go ahead",
        schema=Result,
    )

    assert result == Result(intent="apply")
    assert models.request["model"] == "gemini-test"
    assert models.request["contents"] == "go ahead"
    config = models.request["config"]
    assert config.response_mime_type == "application/json"
    assert config.response_schema is Result
    assert config.temperature == 0


def test_diagnostics_do_not_expose_api_key(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "example-project")
    service = LLMService(api_key="never-log-this", model="gemini-test")

    diagnostics = service.diagnostics()

    assert diagnostics["configured"] is True
    assert diagnostics["api_mode"] == "gemini_developer_api"
    assert diagnostics["cloud_project_configured"] is True
    assert "key" not in " ".join(diagnostics).lower()
    assert "never-log-this" not in str(diagnostics)


@pytest.mark.skipif(not os.getenv("GEMINI_API_KEY"), reason="GEMINI_API_KEY is not configured")
def test_live_gemini_structured_output():
    """Opt-in deployment/integration probe; never uses customer information."""
    service = LLMService(
        api_key=os.environ["GEMINI_API_KEY"],
        model=os.getenv("GEMINI_MODEL"),
    )

    result = service.chat_json(
        workflow="live_integration_test",
        system_prompt="Return the requested intent using the supplied schema.",
        user_message="The customer wants to start an application.",
        schema=Result,
    )

    assert result.intent

@pytest.mark.parametrize("output, expected", [
    ('{"reply":"Congratulations on the upcoming wedding! [[ACTION]]"}', "success"),
    ('{"reply":"You are approved for 500000."}', "fallback_validation"),
    ('{"reply":""}', "fallback_validation"),
    ('invalid json', "fallback_error_ValidationError"),
])
def test_natural_reply_preserves_required_prompt(output, expected):
    service = LLMService(api_key="test-key")
    class Models:
        def generate_content(self, **kwargs):
            return SimpleNamespace(text=output, usage_metadata=None)
    service.client = SimpleNamespace(models=Models())
    fallback = "How much would you like to borrow?"
    reply, status = service.generate_natural_reply(
        user_message="need loan for marriage", recent_history=[],
        verified_facts={"stage": "CONSULTATION", "next_required_action": fallback}, fallback_reply=fallback)
    assert status == expected
    assert reply.endswith(fallback)
    assert "500000" not in reply


def test_natural_reply_provider_failure_uses_fallback():
    service = LLMService(api_key="test-key")
    class Models:
        def generate_content(self, **kwargs):
            raise TimeoutError()
    service.client = SimpleNamespace(models=Models())
    assert service.generate_natural_reply(user_message="confirm", recent_history=[],
        verified_facts={"stage": "HUMAN_REVIEW"}, fallback_reply="Confirm these terms.") == (
            "Confirm these terms.", "fallback_error_TimeoutError")


def test_provider_error_diagnostic_redacts_customer_text_and_credentials():
    from app.services.llm_service import _safe_provider_error

    error = SimpleNamespace(message={"message": "failure near A1234567 and 9876543210", "api_key": "AIza" + "A" * 35})
    safe = _safe_provider_error(error, ("A1234567", "9876543210", "AIza" + "A" * 35))

    assert "A1234567" not in safe
    assert "9876543210" not in safe
    assert "AIza" not in safe
    assert len(safe) <= 300


def test_natural_reply_retries_overloaded_primary_with_fallback_model(monkeypatch):
    from google.genai import errors

    monkeypatch.setenv("GEMINI_FALLBACK_MODEL", "gemini-backup")
    service = LLMService(api_key="test-key", model="gemini-primary")

    class Models:
        def __init__(self):
            self.models = []

        def generate_content(self, *, model, **kwargs):
            self.models.append(model)
            if model == "gemini-primary":
                raise errors.ServerError(503, {"error": {"message": "high demand"}})
            return SimpleNamespace(
                text='{"reply":"I’m glad you reached out. [[ACTION]]"}',
                usage_metadata=None,
            )

    models = Models()
    service.client = SimpleNamespace(models=models)
    fallback = "How much would you like to borrow?"
    reply, status = service.generate_natural_reply(
        user_message="hello", recent_history=[],
        verified_facts={"stage": "CONSULTATION", "next_required_action": fallback},
        fallback_reply=fallback,
    )

    assert models.models == ["gemini-primary", "gemini-backup"]
    assert reply == f"I’m glad you reached out. {fallback}"
    assert status == "success"

@pytest.mark.parametrize("reply", [
    "Thanks for sharing. What is your PAN?",
    "Your application has been approved. Could you share your income and PAN?",
    "The EMI is ₹999. Could you share your income and PAN?",
])
def test_unverified_claim_or_missing_bundled_field_falls_back(reply):
    from app.services.llm_service import validate_natural_reply
    assert validate_natural_reply(reply, {"next_required_fields": ["monthly_income", "pan"]}) is None


def test_complete_bundled_question_is_the_whole_reply():
    from app.services.llm_service import validate_natural_reply
    reply = "Let's see what fits your wedding budget. Could you share your monthly income and PAN?"
    assert validate_natural_reply(reply, {"next_required_fields": ["monthly_income", "pan"]}) == reply


def test_action_placeholder_must_be_a_complete_sentence():
    from app.services.llm_service import validate_natural_reply
    facts = {"next_required_action": "How much would you like to borrow?"}
    assert validate_natural_reply("How much today, [[ACTION]]?", facts) is None
    assert validate_natural_reply("Welcome. [[ACTION]]", facts) == "Welcome. How much would you like to borrow?"


def test_selected_tenure_reply_uses_verified_placeholders_instead_of_template_numbers():
    from app.services.llm_service import validate_natural_reply
    from app.services.reply_facts import reply_facts

    state = {"stage": "CONSULTATION", "purpose": "college", "loan_amount": 1_500_000,
             "tenure_months": 36}
    cards = [{"amount": 1_500_000, "months": 36, "rate": 14, "emi": 51266.44,
              "total": 1845591.84, "interest": 345591.84}]
    facts = reply_facts(state, {}, cards, [],
                        "I’ve selected 36 months at ₹51,266.44 per month. Shall I check which offer you qualify for?")

    assert facts["claims"]["TENURE"] == "36 months"
    assert facts["claims"]["EMI"] == "₹51,266.44 per month"
    assert set(facts["required_claims"]) == {"TENURE", "EMI"}
    assert validate_natural_reply(
        "That keeps your college costs predictable at [[EMI]] over [[TENURE]]. [[ACTION]]",
        {**facts, "next_required_action": "Shall I check which offer you qualify for?"},
    ) == "That keeps your college costs predictable at ₹51,266.44 per month over 36 months. Shall I check which offer you qualify for?"



def test_unavailable_gemini_model_uses_deterministic_reply():
    from google.genai import errors

    service = LLMService(api_key="test-key", model="missing-model")

    class Models:
        def generate_content(self, **kwargs):
            raise errors.ClientError(404, {"error": {"message": "Model not found"}})

    service.client = SimpleNamespace(models=Models())
    reply, status = service.generate_natural_reply(
        user_message="confirm", recent_history=[], verified_facts={"stage": "HUMAN_REVIEW"},
        fallback_reply="Confirm these terms.",
    )
    assert reply == "Confirm these terms."
    assert status.startswith("fallback_error")


@pytest.mark.parametrize("template", [
    "Our [[GUIDANCE]] helps us determine the terms.",
    "[[GUIDANCE]].",
    "Welcome. Welcome. [[GUIDANCE]]",
    "Welcome. [[GUIDANCE]] How much would you like to borrow? How much can you pay?",
])
def test_rejects_broken_or_repeated_rendered_sentences(template):
    from app.services.llm_service import validate_natural_reply

    facts = {"claims": {"GUIDANCE": "The annual interest rate is 14% p.a."}, "required_claims": ["GUIDANCE"]}
    assert validate_natural_reply(template, facts) is None
    assert validate_natural_reply("[[GUIDANCE]]", facts) == facts["claims"]["GUIDANCE"]
