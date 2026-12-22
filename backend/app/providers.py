from __future__ import annotations

import json
import logging
from typing import Any, Callable, Protocol

import httpx

from .config import settings
from .evidence import EvidenceSpan
from .prompts import SYSTEM_INSTRUCTIONS, build_classification_prompt
from .schemas import build_llm_response_schema


logger = logging.getLogger("briefready.providers")

_VALID_GROQ_REASONING_EFFORTS = {"low", "medium", "high"}
_SCHEMA_REJECT_HINTS = (
    "json_schema",
    "response_format",
    "structured output",
    "schema",
    "strict",
)


class ProviderNotConfigured(Exception):
    """Raised when the selected LLM provider is unsupported or missing credentials."""


class ProviderFailure(Exception):
    """Raised when an LLM provider fails, times out, rate-limits, or returns invalid output."""


class LLMProvider(Protocol):
    """Provider-independent interface for evidence-ID classification."""

    name: str
    model: str

    def generate_classification(
        self,
        source: str,
        evidence_spans: list[EvidenceSpan],
        ambiguity_candidates: list[EvidenceSpan],
        feedback: str | None = None,
    ) -> dict[str, Any]:
        ...


def _parse_json_object(content: Any, provider_label: str) -> dict[str, Any]:
    if not isinstance(content, str) or not content.strip():
        raise ProviderFailure(f"{provider_label} returned an empty model response.")

    logger.debug("Raw %s output:\n%s", provider_label, content[:4000])

    try:
        data = json.loads(content)
    except json.JSONDecodeError as exc:
        logger.warning("Invalid JSON from %s: %s", provider_label, content[:500])
        raise ProviderFailure(f"{provider_label} generated invalid JSON.") from exc

    if not isinstance(data, dict):
        raise ProviderFailure(f"{provider_label} response must be a JSON object.")

    return data


def _extract_error_message_safe(response: httpx.Response) -> str:
    """Extract a short provider error message without exposing headers or secrets."""
    try:
        body = response.json()
        if isinstance(body, dict):
            err = body.get("error")
            if isinstance(err, dict):
                msg = err.get("message")
                if isinstance(msg, str) and msg.strip():
                    return msg.strip()[:300]
            elif isinstance(err, str) and err.strip():
                return err.strip()[:300]
    except ValueError:
        pass
    return ""


def _should_fallback_to_json_object(response: httpx.Response) -> bool:
    """Return True only when a 400 error clearly indicates unsupported json_schema mode."""
    if response.status_code != 400:
        return False
    msg = _extract_error_message_safe(response).lower()
    return any(hint in msg for hint in _SCHEMA_REJECT_HINTS)


class OllamaProvider:
    """Local Ollama provider delegating to the provided call_fn for test compatibility."""

    name = "ollama"

    def __init__(
        self,
        model: str | None = None,
        call_fn: Callable[
            [str, list[EvidenceSpan], list[EvidenceSpan], str | None],
            dict[str, Any],
        ]
        | None = None,
    ) -> None:
        self.model = model or settings.ollama_model
        self._call_fn = call_fn

    def generate_classification(
        self,
        source: str,
        evidence_spans: list[EvidenceSpan],
        ambiguity_candidates: list[EvidenceSpan],
        feedback: str | None = None,
    ) -> dict[str, Any]:
        if self._call_fn is None:
            raise ProviderNotConfigured("Ollama caller is not configured.")
        return self._call_fn(source, evidence_spans, ambiguity_candidates, feedback)


class GroqProvider:
    """
    Hosted Groq provider using the OpenAI-compatible Chat Completions endpoint.

    Uses strict `json_schema` structured outputs first; if the configured model
    explicitly rejects `json_schema` with HTTP 400, retries once with `json_object`
    mode while keeping all strict local Pydantic and evidence-ID checks intact.
    """

    name = "groq"

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        timeout: float | None = None,
        max_completion_tokens: int | None = None,
        reasoning_effort: str | None = None,
    ) -> None:
        self.api_key = (api_key if api_key is not None else settings.groq_api_key).strip()
        self.base_url = (
            base_url if base_url is not None else settings.groq_base_url
        ).rstrip("/")
        self.model = (model if model is not None else settings.groq_model).strip()
        self.timeout = timeout if timeout is not None else settings.groq_timeout
        self.max_completion_tokens = (
            max_completion_tokens
            if max_completion_tokens is not None
            else settings.groq_max_completion_tokens
        )
        effort = (
            reasoning_effort
            if reasoning_effort is not None
            else settings.groq_reasoning_effort
        ).strip().lower()
        self.reasoning_effort = (
            effort if effort in _VALID_GROQ_REASONING_EFFORTS else "low"
        )

    def _build_payload(
        self,
        user_prompt: str,
        response_format: dict[str, Any],
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.model,
            "temperature": 0,
            "max_completion_tokens": self.max_completion_tokens,
            "response_format": response_format,
            "messages": [
                {"role": "system", "content": SYSTEM_INSTRUCTIONS},
                {"role": "user", "content": user_prompt},
            ],
        }
        # Only attach reasoning_effort for models known to support it (e.g. gpt-oss).
        if "gpt-oss" in self.model.lower():
            payload["reasoning_effort"] = self.reasoning_effort
        return payload

    def _post_chat_completion(
        self,
        url: str,
        headers: dict[str, str],
        payload: dict[str, Any],
    ) -> httpx.Response:
        try:
            with httpx.Client(timeout=self.timeout) as client:
                return client.post(url, headers=headers, json=payload)
        except httpx.TimeoutException as exc:
            raise ProviderFailure(
                "Groq API request timed out. Please try again."
            ) from exc
        except httpx.RequestError as exc:
            raise ProviderFailure(
                "Cannot connect to Groq API. Check network connectivity and service status."
            ) from exc

    def _handle_http_error(self, response: httpx.Response) -> None:
        status = response.status_code
        if status in (401, 403):
            logger.error("Groq authentication failed with HTTP %s.", status)
            raise ProviderNotConfigured(
                "Groq API authentication failed. Verify GROQ_API_KEY configuration."
            )
        if status == 429:
            logger.warning("Groq API rate limit hit (HTTP 429).")
            raise ProviderFailure(
                "Groq API rate limit exceeded. Please wait a moment and retry."
            )
        err_msg = _extract_error_message_safe(response)
        logger.error("Groq API returned HTTP %s: %s", status, err_msg)
        if status >= 500:
            raise ProviderFailure(
                f"Groq API is temporarily unavailable (HTTP {status}). Please retry."
            )
        raise ProviderFailure(
            f"Groq API rejected the request (HTTP {status})."
        )

    def generate_classification(
        self,
        source: str,
        evidence_spans: list[EvidenceSpan],
        ambiguity_candidates: list[EvidenceSpan],
        feedback: str | None = None,
    ) -> dict[str, Any]:
        if not self.api_key:
            raise ProviderNotConfigured(
                "GROQ_API_KEY is not configured. Set GROQ_API_KEY in the backend environment."
            )
        if not self.model:
            raise ProviderNotConfigured(
                "GROQ_MODEL is not configured. Set GROQ_MODEL in the backend environment."
            )

        url = f"{self.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        evidence_ids = [span.id for span in evidence_spans]
        ambiguity_ids = [span.id for span in ambiguity_candidates]
        schema = build_llm_response_schema(evidence_ids, ambiguity_ids)
        user_prompt = build_classification_prompt(
            source, evidence_spans, ambiguity_candidates, feedback
        )

        logger.debug(
            "Calling Groq model=%s (spans=%s, ambs=%s, mode=json_schema)",
            self.model,
            len(evidence_spans),
            len(ambiguity_candidates),
        )

        schema_format = {
            "type": "json_schema",
            "json_schema": {
                "name": "briefready_analysis",
                "strict": True,
                "schema": schema,
            },
        }
        response = self._post_chat_completion(
            url, headers, self._build_payload(user_prompt, schema_format)
        )

        if _should_fallback_to_json_object(response):
            logger.warning(
                "Groq model '%s' rejected json_schema response_format; "
                "retrying with json_object mode and strict local validation.",
                self.model,
            )
            fallback_prompt = (
                f"{user_prompt}\n\n"
                "Return ONLY a single JSON object matching this exact schema:\n"
                f"{json.dumps(schema)}"
            )
            response = self._post_chat_completion(
                url,
                headers,
                self._build_payload(fallback_prompt, {"type": "json_object"}),
            )

        if response.status_code >= 400:
            self._handle_http_error(response)

        try:
            result = response.json()
        except ValueError as exc:
            raise ProviderFailure("Groq API returned an invalid JSON envelope.") from exc

        choices = result.get("choices") if isinstance(result, dict) else None
        if not isinstance(choices, list) or not choices:
            raise ProviderFailure("Groq API returned no completion choices.")

        message = choices[0].get("message") if isinstance(choices[0], dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        return _parse_json_object(content, "Groq API")


def create_provider(
    provider_name: str | None = None,
    ollama_call_fn: Callable[
        [str, list[EvidenceSpan], list[EvidenceSpan], str | None],
        dict[str, Any],
    ]
    | None = None,
) -> LLMProvider:
    """Instantiate the explicitly configured LLM provider with NO silent fallback."""
    selected = (
        provider_name if provider_name is not None else settings.llm_provider
    ).strip().lower()

    if selected == "ollama":
        return OllamaProvider(model=settings.ollama_model, call_fn=ollama_call_fn)

    if selected == "groq":
        if not settings.groq_api_key.strip():
            raise ProviderNotConfigured(
                "GROQ_API_KEY is not configured. Set GROQ_API_KEY in the backend environment."
            )
        return GroqProvider()

    raise ProviderNotConfigured(
        f"LLM provider '{selected}' is not supported."
    )
