import os
from importlib.metadata import version
from time import perf_counter
from typing import TypeVar

from google import genai
from google.genai import errors, types
from pydantic import BaseModel

from app.core.logger import StructuredLogger

logger = StructuredLogger("LLMService")
SchemaT = TypeVar("SchemaT", bound=BaseModel)


class LLMService:
    def __init__(self, api_key: str | None, model: str | None = None):
        self.model = model or os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite")
        self.client = genai.Client(
            api_key=api_key,
            vertexai=False,
            http_options=types.HttpOptions(timeout=30000),
        ) if api_key else None

    @property
    def configured(self) -> bool:
        return self.client is not None

    def diagnostics(self) -> dict:
        """Non-secret provider configuration suitable for health checks."""
        return {
            "provider": "google_gemini",
            "configured": self.configured,
            "model": self.model,
            "api_mode": "gemini_developer_api",
            "endpoint": "generativelanguage.googleapis.com",
            "sdk_version": version("google-genai"),
            "cloud_project_configured": bool(os.getenv("GOOGLE_CLOUD_PROJECT")),
        }

    @staticmethod
    def _usage(response) -> dict:
        usage = getattr(response, "usage_metadata", None)
        return {
            "input_tokens": getattr(usage, "prompt_token_count", None),
            "output_tokens": getattr(usage, "candidates_token_count", None),
            "total_tokens": getattr(usage, "total_token_count", None),
        }

    def chat_json(
        self, *, workflow: str, system_prompt: str, user_message: str,
        schema: type[SchemaT],
    ) -> SchemaT:
        if self.client is None:
            raise RuntimeError("Conversation model unavailable")
        started = perf_counter()
        try:
            response = self.client.models.generate_content(
                model=self.model,
                contents=user_message,
                config=types.GenerateContentConfig(
                    system_instruction=system_prompt,
                    response_mime_type="application/json",
                    response_schema=schema,
                    temperature=0,
                ),
            )
            text = response.text
            if not text:
                raise ValueError("Gemini returned no text output")
            result = schema.model_validate_json(text)
            logger.info(
                "llm_request", workflow=workflow, provider="google_gemini",
                model=self.model, status="success",
                latency_ms=round((perf_counter() - started) * 1000),
                **self._usage(response),
            )
            return result
        except errors.APIError as exc:
            logger.exception(
                "llm_request", workflow=workflow, provider="google_gemini",
                model=self.model, status="error", http_status=getattr(exc, "code", None),
                error_type=type(exc).__name__, error_message=str(getattr(exc, "message", exc))[:500],
                latency_ms=round((perf_counter() - started) * 1000),
            )
            raise
        except Exception as exc:
            logger.exception(
                "llm_request", workflow=workflow, provider="google_gemini",
                model=self.model, status="error", error_type=type(exc).__name__,
                error_message=str(exc)[:500],
                latency_ms=round((perf_counter() - started) * 1000),
            )
            raise
