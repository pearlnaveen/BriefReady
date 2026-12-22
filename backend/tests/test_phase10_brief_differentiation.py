from unittest.mock import patch

import pytest

from app.analyzer import (
    _UNSTATED_OBJECTIVE_FALLBACK,
    _build_evidence_map,
    _has_excessive_objective_overlap,
    analyze_request,
    build_brief,
    validate_analysis_response,
)
from app.evidence import extract_ambiguity_candidates, extract_evidence_spans
from app.pdf_export import generate_brief_pdf
from app.prompts import SYSTEM_INSTRUCTIONS
from app.schemas import ExportPdfRequest, LLMClassificationOutput, Requirement
from tests.test_pdf_export import _extract_pdf_text


def test_system_prompt_defines_distinct_objective_rules():
    lower = SYSTEM_INSTRUCTIONS.lower()
    assert "objective field rules" in lower
    assert "empty string" in lower
    assert "do not invent business goals" in lower


def test_portfolio_overlapping_objective_falls_back_cleanly_while_preserving_scope():
    source = (
        "Build a personal portfolio website with an About page and a Projects gallery."
    )
    mock_payload = {
        "project_title": "Personal Portfolio Website",
        "objective": "Build a personal portfolio website with an About page and a Projects gallery.",
        "requirements": [
            {
                "status": "confirmed",
                "evidence_id": "E1",
                "category": "Functional",
                "statement": "Build a personal portfolio website with an About page.",
                "explanation": "Explicitly requested.",
                "client_question": None,
            },
            {
                "status": "confirmed",
                "evidence_id": "E1",
                "category": "Functional",
                "statement": "Include a Projects gallery.",
                "explanation": "Explicitly requested.",
                "client_question": None,
            },
        ],
        "ambiguity_flags": [],
        "unresolved_decisions": [],
        "assumptions": [],
    }

    with patch("app.analyzer.call_ollama", return_value=mock_payload):
        result = analyze_request(source)

    assert result.brief.objective == _UNSTATED_OBJECTIVE_FALLBACK
    assert "that includes" not in result.brief.scope_summary.lower()
    assert result.brief.confirmed_scope == [
        "Build a personal portfolio website with an About page.",
        "Include a Projects gallery.",
    ]
    assert "About page" in result.brief.scope_summary
    assert "Projects gallery" in result.brief.scope_summary
    spans = extract_evidence_spans(source)
    ambs = extract_ambiguity_candidates(source)
    assert validate_analysis_response(result, source, _build_evidence_map(spans, ambs)) == []


@pytest.mark.parametrize(
    ("title", "source", "explicit_objective", "statements"),
    [
        (
            "SaaS Platform",
            "Build a SaaS platform with billing, analytics, and user management to streamline operations.",
            "Streamline subscription operations for internal teams and paying accounts.",
            [
                "Build a SaaS platform with billing, analytics, and user management.",
            ],
        ),
        (
            "Clinic Portal",
            "Develop a clinic portal with patient and doctor dashboards to reduce missed appointments.",
            "Reduce missed appointments through clearer coordination between patients and clinicians.",
            [
                "Develop a clinic portal with patient and doctor dashboards.",
            ],
        ),
        (
            "E-Commerce Store",
            "Create an e-commerce application with product catalog, shopping cart, and order management to increase online sales.",
            "Increase online sales with a self-service purchasing experience.",
            [
                "Create an e-commerce application with product catalog, shopping cart, and order management.",
            ],
        ),
        (
            "AI Document Analyzer",
            "Build an AI-powered document analysis application to accelerate contract review.",
            "Accelerate contract review by helping analysts extract key findings faster.",
            [
                "Build an AI-powered document analysis application.",
                "Include automated contract extraction.",
            ],
        ),
    ],
)
def test_multi_domain_explicit_objectives_stay_distinct_and_preserved(
    title: str, source: str, explicit_objective: str, statements: list[str]
):
    spans = extract_evidence_spans(source)
    mock_payload = {
        "project_title": title,
        "objective": explicit_objective,
        "requirements": [
            {
                "status": "confirmed",
                "evidence_id": spans[0].id,
                "category": "Functional",
                "statement": stmt,
                "explanation": "Explicitly requested.",
                "client_question": None,
            }
            for stmt in statements
        ],
        "ambiguity_flags": [],
        "unresolved_decisions": [],
        "assumptions": [],
    }

    with patch("app.analyzer.call_ollama", return_value=mock_payload):
        result = analyze_request(source)

    assert result.brief.objective == explicit_objective
    assert result.brief.objective != result.brief.scope_summary
    assert result.brief.confirmed_scope == statements
    assert "that includes" not in result.brief.scope_summary.lower()


def test_single_confirmed_requirement_and_empty_confirmed_scope():
    single_llm = LLMClassificationOutput.model_validate(
        {
            "project_title": "Single Feature",
            "objective": "Create a booking form for walk-in guests.",
            "requirements": [],
        }
    )
    single_req = [
        Requirement(
            id="REQ-001",
            category="Functional",
            statement="Create a booking form for walk-in guests.",
            status="confirmed",
            evidence_quote="booking form",
            explanation="Explicit.",
        )
    ]
    single_brief = build_brief(single_llm, single_req, [])
    assert single_brief.objective == _UNSTATED_OBJECTIVE_FALLBACK
    assert single_brief.scope_summary == "Create a booking form for walk-in guests."
    assert single_brief.confirmed_scope == ["Create a booking form for walk-in guests."]

    empty_llm = LLMClassificationOutput.model_validate(
        {"project_title": "Unspecified Ask", "objective": "", "requirements": []}
    )
    empty_brief = build_brief(empty_llm, [], [])
    assert empty_brief.objective == _UNSTATED_OBJECTIVE_FALLBACK
    assert "No confirmed scope items" in empty_brief.scope_summary
    assert empty_brief.confirmed_scope == []


def test_excessive_overlap_detection_is_conservative():
    scope = ["Build a personal portfolio website.", "Include an About page and a Projects gallery."]
    summary = "Build a personal portfolio website. Additional confirmed scope includes an About page and a Projects gallery."

    # Near-verbatim restatement should trigger fallback.
    assert _has_excessive_objective_overlap(
        "Build a portfolio website with an About page and a Projects gallery.",
        summary,
        scope,
    ) is True

    # Distinct outcome-oriented objective must NOT be falsely discarded.
    assert _has_excessive_objective_overlap(
        "Establish a credible online presence to attract freelance clients.",
        summary,
        scope,
    ) is False


def test_pdf_renders_same_objective_and_scope_summary_consistently():
    source = (
        "Build a personal portfolio website with an About page and a Projects gallery."
    )
    mock_payload = {
        "project_title": "Personal Portfolio Website",
        "objective": "",
        "requirements": [
            {
                "status": "confirmed",
                "evidence_id": "E1",
                "category": "Functional",
                "statement": "Build a personal portfolio website with an About page and a Projects gallery.",
                "explanation": "Explicitly requested.",
                "client_question": None,
            }
        ],
        "ambiguity_flags": [],
        "unresolved_decisions": [],
        "assumptions": [],
    }
    with patch("app.analyzer.call_ollama", return_value=mock_payload):
        result = analyze_request(source)

    pdf_payload = ExportPdfRequest.model_validate(
        {
            **result.model_dump(),
            "completed_checklist_ids": [],
            "clarification_responses": [],
            "edited": False,
        }
    )
    pdf_bytes = generate_brief_pdf(pdf_payload)
    text = _extract_pdf_text(pdf_bytes)
    assert _UNSTATED_OBJECTIVE_FALLBACK in text
    assert result.brief.scope_summary in text
