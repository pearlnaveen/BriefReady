import json
from unittest.mock import MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

from app.analyzer import AnalyzerFailure, analyze_request
from app.config import settings
from app.evidence import extract_ambiguity_candidates, extract_evidence_spans
from app.main import app
from app.providers import (
    DEADLINE_EXCEEDED_MESSAGE,
    GroqProvider,
    ProviderFailure,
    analysis_deadline,
    effective_call_timeout,
)
from app.schemas import AnalysisResponse


SAMPLE_REQUEST = (
    "Build a modern portfolio website. "
    "Include an About page and a Projects gallery."
)
FAKE_KEY = "gsk_test_deadline_dummy_key_123"


def _valid_pass1() -> dict:
    return {
        "project_title": "Portfolio Website",
        "objective": "Showcase portfolio work and background.",
        "requirements": [
            {
                "status": "confirmed",
                "evidence_id": "E1",
                "category": "Functional",
                "statement": "Build a modern portfolio website.",
                "explanation": "Explicitly requested.",
                "client_question": None,
            },
            {
                "status": "confirmed",
                "evidence_id": "E2",
                "category": "Functional",
                "statement": "Include an About page and a Projects gallery.",
                "explanation": "Explicitly requested.",
                "client_question": None,
            },
        ],
        "ambiguity_flags": [
            {
                "evidence_id": "A1",
                "term": "modern",
                "why_unclear": "Subjective design descriptor.",
                "clarification_needed": "Share 2-3 reference websites.",
            }
        ],
        "unresolved_decisions": [],
        "assumptions": [],
    }


def _mock_http_response(status_code: int, body: dict) -> MagicMock:
    resp = MagicMock(spec=httpx.Response)
    resp.status_code = status_code
    resp.json.return_value = body
    return resp


def test_default_backend_deadline_is_below_frontend_timeout():
    assert settings.analysis_timeout_seconds == 240.0
    assert settings.analysis_timeout_seconds < 260.0


def test_effective_call_timeout_clamps_to_remaining_budget():
    clock = [100.0]
    with patch("app.providers.time.monotonic", side_effect=lambda: clock[0]):
        with analysis_deadline(20.0):
            assert effective_call_timeout(60.0) == pytest.approx(20.0)
            clock[0] = 112.0
            assert effective_call_timeout(60.0) == pytest.approx(8.0)
            clock[0] = 120.0
            with pytest.raises(ProviderFailure, match="total time budget"):
                effective_call_timeout(60.0)


def test_deadline_exhausted_before_first_provider_call():
    with patch.object(settings, "llm_provider", "groq"), patch.object(
        settings, "groq_api_key", FAKE_KEY
    ), patch.object(settings, "analysis_timeout_seconds", 0.0), patch.object(
        GroqProvider, "generate_classification"
    ) as mock_gen:
        with pytest.raises(AnalyzerFailure, match="total time budget"):
            analyze_request(SAMPLE_REQUEST)
        mock_gen.assert_not_called()


def test_deadline_exhausted_between_retries_skips_second_attempt():
    clock = [100.0]
    bad_payload = _valid_pass1()
    bad_payload["requirements"][0]["evidence_id"] = "E99"

    def _slow_bad_call(*args, **kwargs):
        clock[0] = 130.0  # Exhaust 20s deadline during attempt 1
        return bad_payload

    with patch("app.providers.time.monotonic", side_effect=lambda: clock[0]), patch.object(
        settings, "llm_provider", "groq"
    ), patch.object(settings, "groq_api_key", FAKE_KEY), patch.object(
        settings, "analysis_timeout_seconds", 20.0
    ), patch.object(
        GroqProvider, "generate_classification", side_effect=_slow_bad_call
    ) as mock_gen:
        with pytest.raises(AnalyzerFailure, match="total time budget"):
            analyze_request(SAMPLE_REQUEST)
        assert mock_gen.call_count == 1


def test_deadline_exhausted_before_pass2_skips_review_and_keeps_pass1():
    clock = [100.0]

    def _slow_valid_call(*args, **kwargs):
        clock[0] = 130.0  # Exhaust 20s deadline during valid pass 1
        return _valid_pass1()

    with patch("app.providers.time.monotonic", side_effect=lambda: clock[0]), patch.object(
        settings, "llm_provider", "groq"
    ), patch.object(settings, "groq_api_key", FAKE_KEY), patch.object(
        settings, "analysis_timeout_seconds", 20.0
    ), patch.object(
        GroqProvider, "generate_classification", side_effect=_slow_valid_call
    ), patch.object(
        GroqProvider, "generate_decision_review"
    ) as mock_review:
        result = analyze_request(SAMPLE_REQUEST)

    mock_review.assert_not_called()
    assert len(result.requirements) == 2
    AnalysisResponse.model_validate(result.model_dump())


def test_pass2_timeout_preserves_verified_pass1_output():
    with patch.object(settings, "llm_provider", "groq"), patch.object(
        settings, "groq_api_key", FAKE_KEY
    ), patch.object(settings, "analysis_timeout_seconds", 60.0), patch.object(
        GroqProvider, "generate_classification", return_value=_valid_pass1()
    ), patch.object(
        GroqProvider,
        "generate_decision_review",
        side_effect=ProviderFailure("Groq API request timed out. Please try again."),
    ):
        result = analyze_request(SAMPLE_REQUEST)

    assert len(result.requirements) == 2
    assert result.unresolved_decisions == []
    AnalysisResponse.model_validate(result.model_dump())


def test_groq_schema_fallback_aborts_when_deadline_expires_after_400():
    clock = [100.0]
    provider = GroqProvider(api_key=FAKE_KEY, model="openai/gpt-oss-20b", timeout=60.0)
    spans = extract_evidence_spans(SAMPLE_REQUEST)
    ambs = extract_ambiguity_candidates(SAMPLE_REQUEST)

    def _reject_and_burn_clock(*args, **kwargs):
        clock[0] = 125.0  # Exhaust 20s deadline on first call
        return _mock_http_response(
            400,
            {"error": {"message": "response_format json_schema not supported"}},
        )

    mock_client = MagicMock()
    mock_post = mock_client.__enter__.return_value.post
    mock_post.side_effect = _reject_and_burn_clock

    with patch("app.providers.time.monotonic", side_effect=lambda: clock[0]), patch(
        "app.providers.httpx.Client", return_value=mock_client
    ):
        with analysis_deadline(20.0):
            with pytest.raises(ProviderFailure, match="total time budget"):
                provider.generate_classification(SAMPLE_REQUEST, spans, ambs)

    # Fallback POST must NOT execute after the shared deadline expired.
    assert mock_post.call_count == 1


def test_groq_retry_and_fallback_succeed_when_budget_remains():
    clock = [100.0]
    provider = GroqProvider(api_key=FAKE_KEY, model="openai/gpt-oss-20b", timeout=60.0)
    spans = extract_evidence_spans(SAMPLE_REQUEST)
    ambs = extract_ambiguity_candidates(SAMPLE_REQUEST)

    unsupported_resp = _mock_http_response(
        400,
        {"error": {"message": "response_format json_schema not supported"}},
    )
    ok_resp = _mock_http_response(
        200,
        {"choices": [{"message": {"content": json.dumps(_valid_pass1())}}]},
    )

    mock_client = MagicMock()
    mock_post = mock_client.__enter__.return_value.post
    mock_post.side_effect = [unsupported_resp, ok_resp]

    with patch("app.providers.time.monotonic", side_effect=lambda: clock[0]), patch(
        "app.providers.httpx.Client", return_value=mock_client
    ):
        with analysis_deadline(30.0):
            data = provider.generate_classification(SAMPLE_REQUEST, spans, ambs)

    assert mock_post.call_count == 2
    assert data["project_title"] == "Portfolio Website"


def test_api_analyze_returns_safe_502_on_deadline_exhaustion():
    client = TestClient(app)
    with patch.object(settings, "llm_provider", "groq"), patch.object(
        settings, "groq_api_key", FAKE_KEY
    ), patch.object(settings, "analysis_timeout_seconds", 0.0):
        resp = client.post("/api/analyze", json={"request_text": SAMPLE_REQUEST})

    assert resp.status_code == 502
    assert resp.json()["detail"] == DEADLINE_EXCEEDED_MESSAGE
    assert FAKE_KEY not in resp.text
    assert SAMPLE_REQUEST not in resp.text
