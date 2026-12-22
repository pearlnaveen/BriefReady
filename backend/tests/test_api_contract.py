from unittest.mock import patch

from fastapi.testclient import TestClient

from app.analyzer import AnalyzerFailure, AnalyzerNotConfigured
from app.main import app


client = TestClient(app)

VALID_REQUEST = (
    "Build a modern portfolio website. "
    "Include an About page and a Projects gallery."
)


def _mock_llm_payload() -> dict:
    return {
        "project_title": "Portfolio Website",
        "objective": "Showcase portfolio work and background.",
        "requirements": [
            {
                "status": "confirmed",
                "evidence_id": "E1",
                "category": "Functional",
                "statement": "Build a portfolio website.",
                "explanation": "Explicitly requested.",
                "client_question": None,
            },
            {
                "status": "confirmed",
                "evidence_id": "E2",
                "category": "Functional",
                "statement": "Include an About page and Projects gallery.",
                "explanation": "Explicitly requested.",
                "client_question": None,
            },
            {
                "status": "missing",
                "evidence_id": None,
                "category": "Design",
                "statement": "Visual references and brand colors are not specified.",
                "explanation": "Missing from request.",
                "client_question": "What visual style or brand colors should be used?",
            },
        ],
        "ambiguity_flags": [
            {
                "evidence_id": "A1",
                "term": "modern",
                "why_unclear": "Subjective design preference.",
                "clarification_needed": "Share 2-3 reference websites you like.",
            }
        ],
        "unresolved_decisions": [],
        "assumptions": [],
    }


def test_health_endpoint_contract():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "briefready-api"}


def test_cors_allows_configured_frontend_origin():
    for origin in ("http://localhost:5173", "http://127.0.0.1:5173"):
        response = client.options(
            "/api/analyze",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Content-Type",
            },
        )
        assert response.status_code == 200
        assert response.headers.get("access-control-allow-origin") == origin


def test_cors_rejects_unconfigured_origin():
    response = client.options(
        "/api/analyze",
        headers={
            "Origin": "http://evil.example",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Content-Type",
        },
    )
    assert response.status_code == 400


def test_analyze_422_detail_is_array_of_messages():
    response = client.post("/api/analyze", json={"request_text": "short"})
    assert response.status_code == 422
    data = response.json()
    assert isinstance(data["detail"], list)
    assert len(data["detail"]) >= 1
    assert "msg" in data["detail"][0]


def test_analyze_503_when_provider_not_configured():
    with patch(
        "app.main.analyze_request",
        side_effect=AnalyzerNotConfigured("Provider not configured"),
    ):
        response = client.post("/api/analyze", json={"request_text": VALID_REQUEST})
    assert response.status_code == 503
    assert response.json()["detail"] == "Provider not configured"


def test_analyze_502_when_analyzer_fails():
    with patch(
        "app.main.analyze_request",
        side_effect=AnalyzerFailure("Ollama returned invalid JSON."),
    ):
        response = client.post("/api/analyze", json={"request_text": VALID_REQUEST})
    assert response.status_code == 502
    assert "invalid JSON" in response.json()["detail"]


def test_analyze_200_matches_frontend_response_shape():
    with patch("app.analyzer.call_ollama", return_value=_mock_llm_payload()):
        response = client.post("/api/analyze", json={"request_text": VALID_REQUEST})
    assert response.status_code == 200
    body = response.json()

    expected_top_keys = {
        "original_request",
        "requirements",
        "ambiguity_flags",
        "unresolved_decisions",
        "brief",
        "deliverables_checklist",
        "client_questions",
        "acceptance_criteria",
        "analysis_note",
    }
    assert set(body.keys()) == expected_top_keys
    assert set(body["brief"].keys()) == {
        "project_title",
        "objective",
        "scope_summary",
        "confirmed_scope",
        "unresolved_fields",
        "assumptions",
    }
    assert body["original_request"] == VALID_REQUEST
    assert body["ambiguity_flags"][0]["evidence_quote"] == "modern"
    assert len(body["deliverables_checklist"]) == 2
    assert all(
        item["source_requirement_id"] is not None
        for item in body["deliverables_checklist"]
    )
    assert len(body["client_questions"]) == 2
