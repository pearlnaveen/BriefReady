import logging
from unittest.mock import MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.analyzer import analyze_request
from app.config import settings
from app.main import app
from app.rate_limit import SlidingWindowRateLimiter, analyze_rate_limiter
from app.providers import GroqProvider, ProviderFailure
from app.schemas import (
    MAX_PDF_ANSWER_CHARS,
    MAX_PDF_CHECKLIST_ITEMS,
    MAX_PDF_CLARIFICATIONS,
    MAX_PDF_DECISION_ID_CHARS,
    MAX_PDF_QUESTION_CHARS,
    MAX_PDF_REQUIREMENTS,
    AnalyzeRequest,
    ExportPdfRequest,
)


client = TestClient(app)


def _valid_pdf_payload(**overrides) -> dict:
    base = {
        "original_request": "Build a modern booking portal for a local dental clinic.",
        "brief": {
            "project_title": "Dental Booking Portal",
            "objective": "Allow patients to book appointments online.",
            "scope_summary": "Online booking portal for patients.",
            "confirmed_scope": ["Allow patients to book appointments online."],
            "unresolved_fields": ["Reminder notification channel."],
            "assumptions": [],
        },
        "requirements": [
            {
                "id": "REQ-001",
                "category": "Functional",
                "statement": "Allow patients to book appointments online.",
                "status": "confirmed",
                "evidence_quote": "booking portal",
                "explanation": "Explicitly requested.",
                "client_question": None,
            }
        ],
        "ambiguity_flags": [],
        "unresolved_decisions": [],
        "deliverables_checklist": [
            {
                "id": "CHK-001",
                "item": "Booking portal",
                "detail": "Patients can book visits.",
                "status": "ready",
                "source_requirement_id": "REQ-001",
            }
        ],
        "completed_checklist_ids": ["CHK-001"],
        "client_questions": [],
        "clarification_responses": [],
        "analysis_note": "AI-generated draft. Review and confirm all details with the client.",
        "edited": False,
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# B1. Centralized request length configuration & boundary validation
# ---------------------------------------------------------------------------


def test_analyze_request_accepts_exact_max_and_rejects_overflow():
    max_len = settings.max_request_chars
    req = AnalyzeRequest(request_text="a" * max_len)
    assert len(req.request_text) == max_len

    with pytest.raises(ValidationError):
        AnalyzeRequest(request_text="a" * (max_len + 1))

    resp = client.post("/api/analyze", json={"request_text": "a" * (max_len + 1)})
    assert resp.status_code == 422


def test_export_pdf_request_uses_configured_max_request_chars():
    max_len = settings.max_request_chars
    exact = ExportPdfRequest.model_validate(
        _valid_pdf_payload(original_request="x" * max_len)
    )
    assert len(exact.original_request) == max_len

    resp = client.post(
        "/api/export/pdf", json=_valid_pdf_payload(original_request="x" * (max_len + 1))
    )
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# B2. Bounded PDF export payloads
# ---------------------------------------------------------------------------


def test_pdf_export_accepts_max_allowed_clarification_boundaries():
    max_clarifications = [
        {
            "decision_id": "d" * MAX_PDF_DECISION_ID_CHARS,
            "question": "q" * MAX_PDF_QUESTION_CHARS,
            "answer": "a" * MAX_PDF_ANSWER_CHARS,
            "status": "resolved",
            "updated_at": "2026-12-22T12:00:00Z",
        }
        for _ in range(MAX_PDF_CLARIFICATIONS)
    ]
    payload = ExportPdfRequest.model_validate(
        _valid_pdf_payload(clarification_responses=max_clarifications)
    )
    assert len(payload.clarification_responses) == MAX_PDF_CLARIFICATIONS


def test_pdf_export_rejects_oversized_clarification_arrays_and_strings():
    # Too many clarification items (51 > 50)
    resp_count = client.post(
        "/api/export/pdf",
        json=_valid_pdf_payload(
            clarification_responses=[
                {
                    "decision_id": f"dec-{i}",
                    "question": "Question?",
                    "answer": "Answer",
                    "status": "resolved",
                }
                for i in range(MAX_PDF_CLARIFICATIONS + 1)
            ]
        ),
    )
    assert resp_count.status_code == 422

    # decision_id too long
    resp_id = client.post(
        "/api/export/pdf",
        json=_valid_pdf_payload(
            clarification_responses=[
                {
                    "decision_id": "d" * (MAX_PDF_DECISION_ID_CHARS + 1),
                    "question": "Question?",
                    "answer": "Answer",
                    "status": "pending",
                }
            ]
        ),
    )
    assert resp_id.status_code == 422

    # question too long
    resp_q = client.post(
        "/api/export/pdf",
        json=_valid_pdf_payload(
            clarification_responses=[
                {
                    "decision_id": "dec-1",
                    "question": "q" * (MAX_PDF_QUESTION_CHARS + 1),
                    "answer": "Answer",
                    "status": "pending",
                }
            ]
        ),
    )
    assert resp_q.status_code == 422

    # answer too long
    resp_a = client.post(
        "/api/export/pdf",
        json=_valid_pdf_payload(
            clarification_responses=[
                {
                    "decision_id": "dec-1",
                    "question": "Question?",
                    "answer": "a" * (MAX_PDF_ANSWER_CHARS + 1),
                    "status": "resolved",
                }
            ]
        ),
    )
    assert resp_a.status_code == 422


def test_pdf_export_rejects_oversized_requirements_and_checklist():
    resp_reqs = client.post(
        "/api/export/pdf",
        json=_valid_pdf_payload(
            requirements=[
                {
                    "id": f"REQ-{i:03d}",
                    "category": "Functional",
                    "statement": "Allow booking.",
                    "status": "confirmed",
                    "evidence_quote": "booking portal",
                    "explanation": "Explicit.",
                    "client_question": None,
                }
                for i in range(MAX_PDF_REQUIREMENTS + 1)
            ]
        ),
    )
    assert resp_reqs.status_code == 422

    resp_chk = client.post(
        "/api/export/pdf",
        json=_valid_pdf_payload(
            deliverables_checklist=[
                {
                    "id": f"CHK-{i:03d}",
                    "item": "Deliverable",
                    "detail": "Detail",
                    "status": "ready",
                    "source_requirement_id": "REQ-001",
                }
                for i in range(MAX_PDF_CHECKLIST_ITEMS + 1)
            ]
        ),
    )
    assert resp_chk.status_code == 422


# ---------------------------------------------------------------------------
# B3. Safe PDF exception boundary
# ---------------------------------------------------------------------------


def test_export_pdf_endpoint_handles_unexpected_reportlab_failure_safely(caplog):
    secret_marker = "CONFIDENTIAL_CLIENT_PAYLOAD_XYZ"
    payload = _valid_pdf_payload(
        original_request=f"Build a portal for {secret_marker} with login."
    )

    with caplog.at_level(logging.ERROR, logger="briefready.api"), patch(
        "app.main.generate_brief_pdf",
        side_effect=RuntimeError(f"/internal/path/secret.py crashed on {secret_marker}"),
    ):
        resp = client.post("/api/export/pdf", json=payload)

    assert resp.status_code == 500
    assert resp.json()["detail"] == "Failed to generate PDF brief. Please try again."
    assert "/internal/path" not in resp.text
    assert secret_marker not in resp.text
    assert secret_marker not in caplog.text
    assert "RuntimeError" in caplog.text


# ---------------------------------------------------------------------------
# C1. Lightweight rate limiting for POST /api/analyze
# ---------------------------------------------------------------------------


def test_sliding_window_rate_limiter_enforces_quota_and_recovers():
    limiter = SlidingWindowRateLimiter(max_clients=2)

    assert limiter.check("ip-1", 2, 60, now=100.0) == (True, 0)
    assert limiter.check("ip-1", 2, 60, now=110.0) == (True, 0)

    allowed, retry_after = limiter.check("ip-1", 2, 60, now=120.0)
    assert allowed is False
    assert retry_after == 40

    # After oldest entry ages out of the 60s window, request succeeds again.
    assert limiter.check("ip-1", 2, 60, now=161.0) == (True, 0)

    # Bound check: adding a 3rd client evicts the least-recently-used key.
    assert limiter.check("ip-2", 2, 60, now=162.0) == (True, 0)
    assert limiter.check("ip-3", 2, 60, now=163.0) == (True, 0)
    assert len(limiter._buckets) == 2


def test_analyze_endpoint_returns_429_with_retry_after_and_ignores_spoofed_xff(
    monkeypatch,
):
    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    monkeypatch.setattr(settings, "rate_limit_max_requests", 2)
    monkeypatch.setattr(settings, "rate_limit_window_seconds", 60)
    analyze_rate_limiter.reset()

    mock_payload = {
        "project_title": "Dental Booking",
        "objective": "Book dental visits.",
        "requirements": [
            {
                "status": "confirmed",
                "evidence_id": "E1",
                "category": "Functional",
                "statement": "Build a modern booking portal.",
                "explanation": "Explicit.",
                "client_question": None,
            }
        ],
        "ambiguity_flags": [],
        "unresolved_decisions": [],
        "assumptions": [],
    }

    with patch("app.analyzer.call_ollama", return_value=mock_payload):
        r1 = client.post(
            "/api/analyze",
            json={"request_text": "Build a modern booking portal."},
            headers={"X-Forwarded-For": "1.1.1.1"},
        )
        r2 = client.post(
            "/api/analyze",
            json={"request_text": "Build a modern booking portal."},
            headers={"X-Forwarded-For": "2.2.2.2"},
        )
        # Spoofing X-Forwarded-For must NOT bypass the peer-IP limit.
        r3 = client.post(
            "/api/analyze",
            json={"request_text": "Build a modern booking portal."},
            headers={"X-Forwarded-For": "3.3.3.3"},
        )

    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r3.status_code == 429
    assert "Retry-After" in r3.headers
    assert int(r3.headers["Retry-After"]) >= 1
    assert "Too many analysis requests" in r3.json()["detail"]

    # Health check and PDF export remain unaffected.
    assert client.get("/health").status_code == 200
    assert client.post("/api/export/pdf", json=_valid_pdf_payload()).status_code == 200


# ---------------------------------------------------------------------------
# C2. Logging & privacy sanitization
# ---------------------------------------------------------------------------


def test_invalid_json_warning_does_not_log_raw_llm_output(caplog):
    secret_output = "PRIVATE_MODEL_OUTPUT_TOKEN_9876"
    provider = GroqProvider(api_key="gsk_dummy_secret_key")

    resp = MagicMock(spec=httpx.Response)
    resp.status_code = 200
    resp.json.return_value = {
        "choices": [{"message": {"content": f"{{broken {secret_output}"}}]
    }

    mock_client = MagicMock()
    mock_client.__enter__.return_value.post.return_value = resp

    with caplog.at_level(logging.INFO, logger="briefready.providers"), patch(
        "app.providers.httpx.Client", return_value=mock_client
    ):
        with pytest.raises(ProviderFailure, match="invalid JSON"):
            provider.generate_classification(
                "Build a booking site with login.", [], []
            )

    assert secret_output not in caplog.text
    assert "gsk_dummy_secret_key" not in caplog.text


def test_schema_validation_warning_does_not_log_raw_input_values(caplog):
    private_phrase = "CONFIDENTIAL_PROJECT_NAME_4321"
    bad_schema_output = {
        "requirements": [
            {
                "status": "invalid_status",
                "evidence_id": "E1",
                "statement": f"Build portal for {private_phrase}",
            }
        ]
    }

    with caplog.at_level(logging.INFO, logger="briefready.analyzer"), patch(
        "app.analyzer.call_ollama", return_value=bad_schema_output
    ):
        with pytest.raises(Exception):
            analyze_request(f"Build portal for {private_phrase} with search.")

    assert private_phrase not in caplog.text


def test_groq_http_error_redacts_api_key_in_logs(caplog):
    fake_key = "gsk_leaked_in_error_body_555"
    provider = GroqProvider(api_key=fake_key)

    resp = MagicMock(spec=httpx.Response)
    resp.status_code = 500
    resp.json.return_value = {"error": {"message": f"Backend failed with key {fake_key}"}}

    mock_client = MagicMock()
    mock_client.__enter__.return_value.post.return_value = resp

    with caplog.at_level(logging.INFO, logger="briefready.providers"), patch(
        "app.providers.httpx.Client", return_value=mock_client
    ):
        with pytest.raises(ProviderFailure):
            provider.generate_classification("Build a booking site.", [], [])

    assert fake_key not in caplog.text
    assert "[REDACTED]" in caplog.text
