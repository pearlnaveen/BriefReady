from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import json
import logging
import time
from typing import Any, Callable, Iterator, Protocol

import httpx

from .config import settings
from .evidence import EvidenceSpan
from .prompts import (
    DECISION_REVIEW_SYSTEM_INSTRUCTIONS,
    SYSTEM_INSTRUCTIONS,
    build_classification_prompt,
    build_decision_review_prompt,
)
from .schemas import build_decision_review_schema, build_llm_response_schema


logger = logging.getLogger("briefready.providers")

_VALID_GROQ_REASONING_EFFORTS = {"low", "medium", "high"}
_SCHEMA_REJECT_HINTS = (
    "json_schema",
    "response_format",
    "structured output",
    "schema",
    "strict",
)


MIN_CALL_BUDGET_SECONDS = 0.05
DEADLINE_EXCEEDED_MESSAGE = (
    "The analysis request exceeded the total time budget. Please retry."
)
_ANALYSIS_DEADLINE: ContextVar[float | None] = ContextVar(
    "briefready_analysis_deadline", default=None
)


def get_remaining_deadline_seconds() -> float | None:
    """Return remaining seconds on the active analysis deadline, or None if unset."""
    deadline = _ANALYSIS_DEADLINE.get()
    if deadline is None:
        return None
    return deadline - time.monotonic()


def effective_call_timeout(configured_timeout: float) -> float:
    """
    Clamp a single provider HTTP call timeout to the remaining shared analysis
    budget, refusing to start a new call once insufficient time remains.
    """
    remaining = get_remaining_deadline_seconds()
    if remaining is None:
        return configured_timeout
    if remaining < MIN_CALL_BUDGET_SECONDS:
        raise ProviderFailure(DEADLINE_EXCEEDED_MESSAGE)
    return min(configured_timeout, remaining)


@contextmanager
def analysis_deadline(timeout_seconds: float) -> Iterator[None]:
    """Scope a shared monotonic deadline across retries and second-pass review."""
    token = _ANALYSIS_DEADLINE.set(time.monotonic() + max(0.0, timeout_seconds))
    try:
        yield
    finally:
        _ANALYSIS_DEADLINE.reset(token)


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

    def generate_decision_review(
        self,
        source: str,
        confirmed_statements: list[str],
        ambiguity_terms: list[str],
    ) -> dict[str, Any]:
        ...


def _parse_json_object(content: Any, provider_label: str) -> dict[str, Any]:
    if not isinstance(content, str) or not content.strip():
        raise ProviderFailure(f"{provider_label} returned an empty model response.")

    logger.debug("Raw %s output:\n%s", provider_label, content[:4000])

    try:
        data = json.loads(content)
    except json.JSONDecodeError as exc:
        logger.warning(
            "Invalid JSON from %s (length=%s, line=%s, col=%s).",
            provider_label,
            len(content),
            exc.lineno,
            exc.colno,
        )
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
        review_fn: Callable[[str, list[str], list[str]], dict[str, Any]] | None = None,
    ) -> None:
        self.model = model or settings.ollama_model
        self._call_fn = call_fn
        self._review_fn = review_fn
        self.last_call_metadata: dict[str, Any] = {}
        self.last_review_metadata: dict[str, Any] = {}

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

    def generate_decision_review(
        self,
        source: str,
        confirmed_statements: list[str],
        ambiguity_terms: list[str],
    ) -> dict[str, Any]:
        if self._review_fn is None:
            return {"unresolved_decisions": []}
        return self._review_fn(source, confirmed_statements, ambiguity_terms)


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
        seed: int | None = -1,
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
        self.seed = settings.groq_seed if seed == -1 else seed
        # Safe per-call metadata (no API keys, headers, or user text).
        self.last_call_metadata: dict[str, Any] = {}
        self.last_review_metadata: dict[str, Any] = {}

    def _build_payload(
        self,
        user_prompt: str,
        response_format: dict[str, Any],
        system_instructions: str = SYSTEM_INSTRUCTIONS,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.model,
            "temperature": 0,
            "max_completion_tokens": self.max_completion_tokens,
            "response_format": response_format,
            "messages": [
                {"role": "system", "content": system_instructions},
                {"role": "user", "content": user_prompt},
            ],
        }
        if self.seed is not None:
            payload["seed"] = self.seed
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
        call_timeout = effective_call_timeout(self.timeout)
        try:
            with httpx.Client(timeout=call_timeout) as client:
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
        if self.api_key and self.api_key in err_msg:
            err_msg = err_msg.replace(self.api_key, "[REDACTED]")
        logger.error("Groq API returned HTTP %s: %s", status, err_msg)
        if status >= 500:
            raise ProviderFailure(
                f"Groq API is temporarily unavailable (HTTP {status}). Please retry."
            )
        raise ProviderFailure(
            f"Groq API rejected the request (HTTP {status})."
        )

    def _execute_structured_call(
        self,
        system_instructions: str,
        user_prompt: str,
        schema_name: str,
        schema: dict[str, Any],
        log_event: str,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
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
        schema_format = {
            "type": "json_schema",
            "json_schema": {
                "name": schema_name,
                "strict": True,
                "schema": schema,
            },
        }
        response_mode = "json_schema"
        request_payload = self._build_payload(
            user_prompt, schema_format, system_instructions
        )
        response = self._post_chat_completion(url, headers, request_payload)

        if _should_fallback_to_json_object(response):
            logger.warning(
                "Groq model '%s' rejected json_schema response_format; "
                "retrying with json_object mode and strict local validation.",
                self.model,
            )
            response_mode = "json_object"
            fallback_prompt = (
                f"{user_prompt}\n\n"
                "Return ONLY a single JSON object matching this exact schema:\n"
                f"{json.dumps(schema)}"
            )
            request_payload = self._build_payload(
                fallback_prompt, {"type": "json_object"}, system_instructions
            )
            response = self._post_chat_completion(url, headers, request_payload)

        if response.status_code >= 400:
            self._handle_http_error(response)

        try:
            result = response.json()
        except ValueError as exc:
            raise ProviderFailure("Groq API returned an invalid JSON envelope.") from exc

        choices = result.get("choices") if isinstance(result, dict) else None
        if not isinstance(choices, list) or not choices:
            raise ProviderFailure("Groq API returned no completion choices.")

        first_choice = choices[0] if isinstance(choices[0], dict) else {}
        message = (
            first_choice.get("message")
            if isinstance(first_choice.get("message"), dict)
            else None
        )
        content = message.get("content") if isinstance(message, dict) else None
        usage = (
            result.get("usage")
            if isinstance(result, dict) and isinstance(result.get("usage"), dict)
            else {}
        )

        sampling_params = {
            "temperature": request_payload.get("temperature"),
            "top_p": request_payload.get("top_p"),
            "seed": request_payload.get("seed"),
            "max_completion_tokens": request_payload.get("max_completion_tokens"),
            "reasoning_effort": request_payload.get("reasoning_effort"),
        }
        metadata = {
            "provider": self.name,
            "model": self.model,
            "response_mode": response_mode,
            "system_fingerprint": (
                result.get("system_fingerprint") if isinstance(result, dict) else None
            ),
            "finish_reason": first_choice.get("finish_reason"),
            "completion_tokens": usage.get("completion_tokens"),
            "prompt_tokens": usage.get("prompt_tokens"),
            "sampling_params": sampling_params,
        }
        logger.info("%s %s", log_event, json.dumps(metadata, sort_keys=True))
        return _parse_json_object(content, "Groq API"), metadata

    def generate_classification(
        self,
        source: str,
        evidence_spans: list[EvidenceSpan],
        ambiguity_candidates: list[EvidenceSpan],
        feedback: str | None = None,
    ) -> dict[str, Any]:
        evidence_ids = [span.id for span in evidence_spans]
        ambiguity_ids = [span.id for span in ambiguity_candidates]
        schema = build_llm_response_schema(evidence_ids, ambiguity_ids)
        user_prompt = build_classification_prompt(
            source, evidence_spans, ambiguity_candidates, feedback
        )
        logger.debug(
            "Calling Groq classification model=%s (spans=%s, ambs=%s)",
            self.model,
            len(evidence_spans),
            len(ambiguity_candidates),
        )
        data, metadata = self._execute_structured_call(
            SYSTEM_INSTRUCTIONS,
            user_prompt,
            "briefready_analysis",
            schema,
            "llm_provider_response",
        )
        self.last_call_metadata = metadata
        return data

    def generate_decision_review(
        self,
        source: str,
        confirmed_statements: list[str],
        ambiguity_terms: list[str],
    ) -> dict[str, Any]:
        schema = build_decision_review_schema()
        user_prompt = build_decision_review_prompt(
            source, confirmed_statements, ambiguity_terms
        )
        logger.debug(
            "Calling Groq decision review model=%s (confirmed=%s, ambs=%s)",
            self.model,
            len(confirmed_statements),
            len(ambiguity_terms),
        )
        data, metadata = self._execute_structured_call(
            DECISION_REVIEW_SYSTEM_INSTRUCTIONS,
            user_prompt,
            "briefready_decision_review",
            schema,
            "llm_decision_review_response",
        )
        self.last_review_metadata = metadata
        return data


def create_provider(
    provider_name: str | None = None,
    ollama_call_fn: Callable[
        [str, list[EvidenceSpan], list[EvidenceSpan], str | None],
        dict[str, Any],
    ]
    | None = None,
    ollama_review_fn: Callable[[str, list[str], list[str]], dict[str, Any]]
    | None = None,
) -> LLMProvider:
    """Instantiate the explicitly configured LLM provider with NO silent fallback."""
    selected = (
        provider_name if provider_name is not None else settings.llm_provider
    ).strip().lower()

    if selected == "ollama":
        return OllamaProvider(
            model=settings.ollama_model,
            call_fn=ollama_call_fn,
            review_fn=ollama_review_fn,
        )

    if selected == "groq":
        if not settings.groq_api_key.strip():
            raise ProviderNotConfigured(
                "GROQ_API_KEY is not configured. Set GROQ_API_KEY in the backend environment."
            )
        return GroqProvider()

    raise ProviderNotConfigured(
        f"LLM provider '{selected}' is not supported."
    )
