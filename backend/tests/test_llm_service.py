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
