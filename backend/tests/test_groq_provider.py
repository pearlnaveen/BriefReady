import json
from unittest.mock import MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

from app.analyzer import (
    AnalyzerFailure,
    AnalyzerNotConfigured,
    _build_evidence_map,
    analyze_request,
    validate_analysis_response,
)
from app.config import settings
from app.evidence import extract_ambiguity_candidates, extract_evidence_spans
from app.main import app
from app.providers import (
    GroqProvider,
    ProviderFailure,
    ProviderNotConfigured,
    create_provider,
)
from app.schemas import AnalysisResponse


PORTFOLIO_REQUEST = (
    "Build a modern portfolio website. "
    "Include an About page and a Projects gallery."
)

TEST_FAKE_KEY = "gsk_test_dummy_key_not_real_12345"


def _valid_llm_payload() -> dict:
    return {
        "project_title": "Portfolio Website",
        "objective": "Showcase background and projects online.",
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
                "clarification_needed": "Share 2-3 example sites showing the style you want.",
            }
        ],
        "unresolved_decisions": [],
        "assumptions": [],
    }


def _mock_http_response(status_code: int, body: dict | str) -> MagicMock:
    resp = MagicMock(spec=httpx.Response)
    resp.status_code = status_code
    if isinstance(body, dict):
        resp.json.return_value = body
    else:
        resp.json.side_effect = ValueError("not json")
    return resp


def _openai_envelope(content: str) -> dict:
    return {"choices": [{"message": {"content": content}}]}


def test_missing_groq_api_key_raises_not_configured_without_ollama_fallback():
    with patch.object(settings, "llm_provider", "groq"), patch.object(
        settings, "groq_api_key", ""
    ), patch("app.analyzer.call_ollama") as mock_ollama:
        with pytest.raises(AnalyzerNotConfigured, match="GROQ_API_KEY"):
            analyze_request(PORTFOLIO_REQUEST)
        mock_ollama.assert_not_called()


def test_create_provider_rejects_unsupported_provider():
    with pytest.raises(ProviderNotConfigured, match="not supported"):
        create_provider("unknown_provider")


def test_create_provider_normalizes_case_and_whitespace():
    from app.providers import OllamaProvider

    with patch.object(settings, "groq_api_key", TEST_FAKE_KEY):
        groq = create_provider("  GROQ  ")
        assert isinstance(groq, GroqProvider)

    ollama = create_provider("  OLLAMA  ")
    assert isinstance(ollama, OllamaProvider)


def test_analyze_request_dispatches_normalized_groq_without_ollama():
    with patch.object(settings, "llm_provider", "  GROQ  "), patch.object(
        settings, "groq_api_key", TEST_FAKE_KEY
    ), patch.object(
        GroqProvider,
        "generate_classification",
        return_value=_valid_llm_payload(),
    ) as mock_groq, patch.object(
        GroqProvider,
        "generate_decision_review",
        return_value={"unresolved_decisions": []},
    ), patch("app.analyzer.call_ollama") as mock_ollama:
        result = analyze_request(PORTFOLIO_REQUEST)

    assert mock_groq.call_count == 1
    mock_ollama.assert_not_called()
    AnalysisResponse.model_validate(result.model_dump())


def test_groq_provider_sends_strict_json_schema_payload():
    provider = GroqProvider(
        api_key=TEST_FAKE_KEY,
        base_url="https://api.groq.com/openai/v1",
        model="openai/gpt-oss-20b",
        timeout=60.0,
        max_completion_tokens=4096,
        reasoning_effort="low",
    )
    spans = extract_evidence_spans(PORTFOLIO_REQUEST)
    ambs = extract_ambiguity_candidates(PORTFOLIO_REQUEST)

    mock_client = MagicMock()
    mock_post = mock_client.__enter__.return_value.post
    mock_post.return_value = _mock_http_response(
        200, _openai_envelope(json.dumps(_valid_llm_payload()))
    )

    with patch("app.providers.httpx.Client", return_value=mock_client):
        result = provider.generate_classification(PORTFOLIO_REQUEST, spans, ambs)

    assert result["project_title"] == "Portfolio Website"
    call_args = mock_post.call_args
    assert call_args.args[0] == "https://api.groq.com/openai/v1/chat/completions"
    assert call_args.kwargs["headers"]["Authorization"] == f"Bearer {TEST_FAKE_KEY}"
    payload = call_args.kwargs["json"]
    assert payload["model"] == "openai/gpt-oss-20b"
    assert payload["temperature"] == 0
    assert payload["reasoning_effort"] == "low"
    assert payload["response_format"]["type"] == "json_schema"
    assert payload["response_format"]["json_schema"]["strict"] is True
    schema = payload["response_format"]["json_schema"]["schema"]
    assert (
        schema["properties"]["requirements"]["items"]["properties"]["evidence_id"][
            "anyOf"
        ][0]["enum"]
        == ["E1", "E2"]
    )


def test_groq_falls_back_to_json_object_when_json_schema_rejected():
    provider = GroqProvider(api_key=TEST_FAKE_KEY, model="openai/gpt-oss-20b")
    spans = extract_evidence_spans(PORTFOLIO_REQUEST)
    ambs = extract_ambiguity_candidates(PORTFOLIO_REQUEST)

    unsupported_resp = _mock_http_response(
        400,
        {"error": {"message": "response_format json_schema is not supported for this model"}},
    )
    ok_resp = _mock_http_response(
        200, _openai_envelope(json.dumps(_valid_llm_payload()))
    )

    mock_client = MagicMock()
    mock_post = mock_client.__enter__.return_value.post
    mock_post.side_effect = [unsupported_resp, ok_resp]

    with patch("app.providers.httpx.Client", return_value=mock_client):
        result = provider.generate_classification(PORTFOLIO_REQUEST, spans, ambs)

    assert mock_post.call_count == 2
    assert mock_post.call_args_list[1].kwargs["json"]["response_format"] == {
        "type": "json_object"
    }
    assert result["project_title"] == "Portfolio Website"


def test_groq_timeout_raises_provider_failure():
    provider = GroqProvider(api_key=TEST_FAKE_KEY)
    mock_client = MagicMock()
    mock_client.__enter__.return_value.post.side_effect = httpx.TimeoutException("slow")

    with patch("app.providers.httpx.Client", return_value=mock_client):
        with pytest.raises(ProviderFailure, match="timed out"):
            provider.generate_classification(
                PORTFOLIO_REQUEST, extract_evidence_spans(PORTFOLIO_REQUEST), []
            )


def test_groq_rate_limit_429_raises_provider_failure():
    provider = GroqProvider(api_key=TEST_FAKE_KEY)
    mock_client = MagicMock()
    mock_client.__enter__.return_value.post.return_value = _mock_http_response(
        429, {"error": {"message": "Rate limit exceeded"}}
    )

    with patch("app.providers.httpx.Client", return_value=mock_client):
        with pytest.raises(ProviderFailure, match="rate limit"):
            provider.generate_classification(
                PORTFOLIO_REQUEST, extract_evidence_spans(PORTFOLIO_REQUEST), []
            )


@pytest.mark.parametrize("status_code", [401, 403])
def test_groq_auth_error_never_exposes_api_key(status_code: int):
    provider = GroqProvider(api_key=TEST_FAKE_KEY)
    mock_client = MagicMock()
    mock_client.__enter__.return_value.post.return_value = _mock_http_response(
        status_code, {"error": {"message": f"Invalid key {TEST_FAKE_KEY}"}}
    )

    with patch("app.providers.httpx.Client", return_value=mock_client):
        with pytest.raises(ProviderNotConfigured, match="authentication failed") as exc:
            provider.generate_classification(
                PORTFOLIO_REQUEST, extract_evidence_spans(PORTFOLIO_REQUEST), []
            )
    assert TEST_FAKE_KEY not in str(exc.value)


def test_groq_network_error_and_5xx_raise_provider_failure():
    provider = GroqProvider(api_key=TEST_FAKE_KEY)
    mock_client = MagicMock()
    mock_client.__enter__.return_value.post.side_effect = httpx.ConnectError("down")

    with patch("app.providers.httpx.Client", return_value=mock_client):
        with pytest.raises(ProviderFailure, match="Cannot connect to Groq"):
            provider.generate_classification(
                PORTFOLIO_REQUEST, extract_evidence_spans(PORTFOLIO_REQUEST), []
            )

    mock_client2 = MagicMock()
    mock_client2.__enter__.return_value.post.return_value = _mock_http_response(
        503, {"error": {"message": "Overloaded"}}
    )
    with patch("app.providers.httpx.Client", return_value=mock_client2):
        with pytest.raises(ProviderFailure, match="temporarily unavailable"):
            provider.generate_classification(
                PORTFOLIO_REQUEST, extract_evidence_spans(PORTFOLIO_REQUEST), []
            )


def test_groq_malformed_json_and_empty_choices():
    provider = GroqProvider(api_key=TEST_FAKE_KEY)
    spans = extract_evidence_spans(PORTFOLIO_REQUEST)

    mock_client = MagicMock()
    mock_client.__enter__.return_value.post.return_value = _mock_http_response(
        200, _openai_envelope("{not valid json")
    )
    with patch("app.providers.httpx.Client", return_value=mock_client):
        with pytest.raises(ProviderFailure, match="invalid JSON"):
            provider.generate_classification(PORTFOLIO_REQUEST, spans, [])

    mock_client2 = MagicMock()
    mock_client2.__enter__.return_value.post.return_value = _mock_http_response(
        200, {"choices": []}
    )
    with patch("app.providers.httpx.Client", return_value=mock_client2):
        with pytest.raises(ProviderFailure, match="no completion choices"):
            provider.generate_classification(PORTFOLIO_REQUEST, spans, [])


def test_groq_invalid_evidence_id_retries_once_then_succeeds():
    bad_payload = _valid_llm_payload()
    bad_payload["requirements"][0]["evidence_id"] = "E99"
    good_payload = _valid_llm_payload()

    with patch.object(settings, "llm_provider", "groq"), patch.object(
        settings, "groq_api_key", TEST_FAKE_KEY
    ), patch.object(
        GroqProvider,
        "generate_classification",
        side_effect=[bad_payload, good_payload],
    ) as mock_gen, patch.object(
        GroqProvider,
        "generate_decision_review",
        return_value={"unresolved_decisions": []},
    ), patch("app.analyzer.call_ollama") as mock_ollama:
        result = analyze_request(PORTFOLIO_REQUEST)

    assert mock_gen.call_count == 2
    mock_ollama.assert_not_called()
    assert result.requirements[0].evidence_quote == "Build a modern portfolio website"
    AnalysisResponse.model_validate(result.model_dump())


def test_groq_persistent_fabricated_evidence_fails_strictly():
    bad_payload = _valid_llm_payload()
    bad_payload["requirements"][0]["evidence_id"] = "fabricated quote text"

    with patch.object(settings, "llm_provider", "groq"), patch.object(
        settings, "groq_api_key", TEST_FAKE_KEY
    ), patch.object(
        GroqProvider,
        "generate_classification",
        side_effect=[bad_payload, bad_payload],
    ) as mock_gen:
        with pytest.raises(AnalyzerFailure, match="Evidence validation failed"):
            analyze_request(PORTFOLIO_REQUEST)

    assert mock_gen.call_count == 2


def test_final_integrity_validation_rejects_tampered_evidence_quote():
    with patch.object(settings, "llm_provider", "groq"), patch.object(
        settings, "groq_api_key", TEST_FAKE_KEY
    ), patch.object(
        GroqProvider,
        "generate_classification",
        return_value=_valid_llm_payload(),
    ), patch.object(
        GroqProvider,
        "generate_decision_review",
        return_value={"unresolved_decisions": []},
    ):
        result = analyze_request(PORTFOLIO_REQUEST)

    spans = extract_evidence_spans(PORTFOLIO_REQUEST)
    ambs = extract_ambiguity_candidates(PORTFOLIO_REQUEST)
    evidence_map = _build_evidence_map(spans, ambs)

    tampered = result.model_copy(deep=True)
    tampered.requirements[0].evidence_quote = "Invented quote not in request"
    issues = validate_analysis_response(tampered, PORTFOLIO_REQUEST, evidence_map)
    assert any("not an exact substring" in i for i in issues)


def test_api_analyze_with_groq_missing_key_returns_503_and_valid_returns_200():
    client = TestClient(app)

    with patch.object(settings, "llm_provider", "groq"), patch.object(
        settings, "groq_api_key", ""
    ):
        resp_503 = client.post("/api/analyze", json={"request_text": PORTFOLIO_REQUEST})
    assert resp_503.status_code == 503
    assert "GROQ_API_KEY" in resp_503.json()["detail"]

    with patch.object(settings, "llm_provider", "groq"), patch.object(
        settings, "groq_api_key", TEST_FAKE_KEY
    ), patch.object(
        GroqProvider,
        "generate_classification",
        return_value=_valid_llm_payload(),
    ), patch.object(
        GroqProvider,
        "generate_decision_review",
        return_value={"unresolved_decisions": []},
    ):
        resp_200 = client.post("/api/analyze", json={"request_text": PORTFOLIO_REQUEST})
    assert resp_200.status_code == 200
    AnalysisResponse.model_validate(resp_200.json())
