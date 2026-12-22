from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.analyzer import (
    MAX_ACCEPTANCE_CRITERIA,
    _build_evidence_map,
    analyze_request,
    build_acceptance_criteria,
    validate_analysis_response,
)
from app.evidence import extract_ambiguity_candidates, extract_evidence_spans
from app.main import app
from app.pdf_export import generate_brief_pdf
from app.schemas import (
    AcceptanceCriterion,
    AnalysisResponse,
    ExportPdfRequest,
    Requirement,
    UnresolvedDecision,
)
from tests.test_pdf_export import _extract_pdf_text


client = TestClient(app)


def _portfolio_source() -> str:
    return (
        "Build a personal portfolio website with an About page and a Projects gallery."
    )


def test_portfolio_generates_explicit_and_suggested_criteria_safely():
    source = _portfolio_source()
    mock_payload = {
        "project_title": "Personal Portfolio Website",
        "objective": "",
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
        "unresolved_decisions": [
            {
                "decision": "Page and section structure",
                "why_it_matters": "Defines navigation and routing.",
                "suggested_question": "Should About and Projects be separate pages or sections?",
                "priority": "high",
            }
        ],
        "assumptions": [],
    }

    with patch("app.analyzer.call_ollama", return_value=mock_payload):
        result = analyze_request(source)

    explicit = [ac for ac in result.acceptance_criteria if ac.basis == "explicit"]
    suggested = [ac for ac in result.acceptance_criteria if ac.basis == "suggested"]

    assert len(explicit) == 2
    assert len(suggested) >= 1
    assert len(result.acceptance_criteria) <= MAX_ACCEPTANCE_CRITERIA

    for ac in explicit:
        assert ac.requires_confirmation is False
        assert ac.source_requirement_id in {"REQ-001", "REQ-002"}
        assert ac.evidence_quote in source

    for ac in suggested:
        assert ac.requires_confirmation is True
        assert ac.evidence_quote is None
        assert ac.criterion not in result.brief.confirmed_scope

    # Confirm Phase 10.2 & 10.5 invariants hold cleanly.
    assert "that includes" not in result.brief.scope_summary.lower()
    assert result.brief.objective == (
        "The overall project objective has not been explicitly stated in the request."
    )
    spans = extract_evidence_spans(source)
    ambs = extract_ambiguity_candidates(source)
    assert validate_analysis_response(result, source, _build_evidence_map(spans, ambs)) == []


def test_acceptance_criterion_schema_rejects_invalid_combinations():
    # Explicit missing requires_confirmation=False
    with pytest.raises(ValidationError):
        AcceptanceCriterion(
            id="AC-001",
            criterion="Website includes About page.",
            basis="explicit",
            source_requirement_id="REQ-001",
            evidence_quote="About page",
            requires_confirmation=True,
        )

    # Explicit missing quote or source_requirement_id
    with pytest.raises(ValidationError):
        AcceptanceCriterion(
            id="AC-002",
            criterion="Website includes About page.",
            basis="explicit",
            source_requirement_id=None,
            evidence_quote="About page",
            requires_confirmation=False,
        )
    with pytest.raises(ValidationError):
        AcceptanceCriterion(
            id="AC-003",
            criterion="Website includes About page.",
            basis="explicit",
            source_requirement_id="REQ-001",
            evidence_quote=None,
            requires_confirmation=False,
        )

    # Suggested pretending not to need confirmation or fabricating quote
    with pytest.raises(ValidationError):
        AcceptanceCriterion(
            id="AC-004",
            criterion="Display correctly on mobile and desktop.",
            basis="suggested",
            requires_confirmation=False,
        )
    with pytest.raises(ValidationError):
        AcceptanceCriterion(
            id="AC-005",
            criterion="Display correctly on mobile and desktop.",
            basis="suggested",
            evidence_quote="mobile and desktop",
            requires_confirmation=True,
        )


def test_explicit_criteria_reject_unknown_unclear_and_non_verbatim_quotes():
    source = "Build a modern portfolio website."
    base = {
        "original_request": source,
        "requirements": [
            {
                "id": "REQ-001",
                "category": "Functional",
                "statement": "Build a portfolio website.",
                "status": "confirmed",
                "evidence_quote": "portfolio website",
                "explanation": "Explicit.",
                "client_question": None,
            },
            {
                "id": "REQ-002",
                "category": "Design",
                "statement": "Modern styling.",
                "status": "unclear",
                "evidence_quote": "modern",
                "explanation": "Subjective.",
                "client_question": "What style?",
            },
        ],
        "ambiguity_flags": [],
        "unresolved_decisions": [],
        "brief": {
            "project_title": "Portfolio",
            "objective": "",
            "scope_summary": "Build a portfolio website.",
            "confirmed_scope": ["Build a portfolio website."],
            "unresolved_fields": ["Modern styling."],
            "assumptions": [],
        },
        "deliverables_checklist": [],
        "client_questions": [],
    }

    # Unknown requirement ID
    with pytest.raises(ValidationError, match="unknown requirement"):
        AnalysisResponse.model_validate(
            {
                **base,
                "acceptance_criteria": [
                    {
                        "id": "AC-001",
                        "criterion": "Portfolio loads.",
                        "basis": "explicit",
                        "source_requirement_id": "REQ-999",
                        "evidence_quote": "portfolio website",
                        "requires_confirmation": False,
                    }
                ],
            }
        )

    # Referencing unclear requirement
    with pytest.raises(ValidationError, match="confirmed requirement"):
        AnalysisResponse.model_validate(
            {
                **base,
                "acceptance_criteria": [
                    {
                        "id": "AC-001",
                        "criterion": "Looks modern.",
                        "basis": "explicit",
                        "source_requirement_id": "REQ-002",
                        "evidence_quote": "modern",
                        "requires_confirmation": False,
                    }
                ],
            }
        )

    # Non-verbatim quote
    with pytest.raises(ValidationError, match="exact source quotation"):
        AnalysisResponse.model_validate(
            {
                **base,
                "acceptance_criteria": [
                    {
                        "id": "AC-001",
                        "criterion": "Portfolio loads.",
                        "basis": "explicit",
                        "source_requirement_id": "REQ-001",
                        "evidence_quote": "fabricated quote",
                        "requires_confirmation": False,
                    }
                ],
            }
        )


def test_build_acceptance_criteria_bounds_to_max_total_and_handles_empty():
    assert build_acceptance_criteria([], [], []) == []

    reqs = [
        Requirement(
            id=f"REQ-{i:03d}",
            category="Functional",
            statement=f"Deliver confirmed capability number {i}.",
            status="confirmed",
            evidence_quote=f"capability {i}",
            explanation="Explicit.",
        )
        for i in range(1, 15)
    ]
    decs = [
        UnresolvedDecision(
            decision=f"Open decision {i}",
            why_it_matters="Impacts architecture.",
            suggested_question=f"How should decision {i} work?",
            priority="high",
        )
        for i in range(1, 15)
    ]
    criteria = build_acceptance_criteria(reqs, [], decs, max_total=20)
    assert len(criteria) == 20
    assert sum(1 for c in criteria if c.basis == "explicit") == 14
    assert sum(1 for c in criteria if c.basis == "suggested") == 6


def test_old_pdf_payload_without_acceptance_criteria_is_backward_compatible():
    raw = {
        "original_request": "Build a personal portfolio website.",
        "brief": {
            "project_title": "Portfolio",
            "objective": "Showcase work online.",
            "scope_summary": "Build a personal portfolio website.",
            "confirmed_scope": ["Build a personal portfolio website."],
            "unresolved_fields": [],
            "assumptions": [],
        },
        "requirements": [],
        "ambiguity_flags": [],
        "unresolved_decisions": [],
        "deliverables_checklist": [],
        "completed_checklist_ids": [],
        "client_questions": [],
        "analysis_note": "AI-generated draft.",
        "edited": False,
    }
    assert "acceptance_criteria" not in raw
    parsed = ExportPdfRequest.model_validate(raw)
    assert parsed.acceptance_criteria == []

    pdf_bytes = generate_brief_pdf(parsed)
    assert pdf_bytes.startswith(b"%PDF-")
    text = _extract_pdf_text(pdf_bytes)
    assert "Evidence-Supported Acceptance Criteria" not in text
    assert "Suggested Acceptance Criteria" not in text

    resp = client.post("/api/export/pdf", json=raw)
    assert resp.status_code == 200


def test_pdf_renders_both_acceptance_criteria_tiers_and_paginates_long_text():
    long_proposal = " ".join(
        [
            "Verify that every agreed workflow supports clear error feedback, "
            "predictable navigation state, and client-approved validation rules."
        ]
        * 12
    )
    # Keep within MAX_PDF_CRITERION_CHARS (1000).
    long_proposal = long_proposal[:950].rsplit(" ", 1)[0] + "."

    raw = {
        "original_request": _portfolio_source(),
        "brief": {
            "project_title": "Personal Portfolio Website",
            "objective": "The overall project objective has not been explicitly stated in the request.",
            "scope_summary": _portfolio_source(),
            "confirmed_scope": [_portfolio_source()],
            "unresolved_fields": [],
            "assumptions": [],
        },
        "requirements": [
            {
                "id": "REQ-001",
                "category": "Functional",
                "statement": "Build a personal portfolio website with an About page and a Projects gallery.",
                "status": "confirmed",
                "evidence_quote": "About page",
                "explanation": "Explicit.",
                "client_question": None,
            }
        ],
        "ambiguity_flags": [],
        "unresolved_decisions": [],
        "deliverables_checklist": [],
        "completed_checklist_ids": [],
        "client_questions": [],
        "acceptance_criteria": [
            {
                "id": "AC-001",
                "criterion": "The portfolio website includes an About page.",
                "basis": "explicit",
                "source_requirement_id": "REQ-001",
                "evidence_quote": "About page",
                "requires_confirmation": False,
            },
            {
                "id": "AC-002",
                "criterion": long_proposal,
                "basis": "suggested",
                "source_requirement_id": None,
                "evidence_quote": None,
                "requires_confirmation": True,
            },
        ],
        "analysis_note": "AI-generated draft.",
        "edited": False,
    }
    pdf_bytes = generate_brief_pdf(ExportPdfRequest.model_validate(raw))
    assert pdf_bytes.startswith(b"%PDF-")
    assert b"%%EOF" in pdf_bytes
    text = _extract_pdf_text(pdf_bytes)
    assert "Evidence-Supported Acceptance Criteria" in text
    assert "Suggested Acceptance Criteria (Requires Client Confirmation)" in text
    assert "AC-001" in text
    assert "REQ-001" in text
    assert "AC-002" in text
    assert "Needs confirmation" in text
    assert "not approved commitments or confirmed scope" in text
    assert "Page 1 of " in text


@pytest.mark.parametrize(
    ("title", "source"),
    [
        ("SaaS Platform", "Build a SaaS platform with billing, analytics, and user management."),
        ("Clinic Portal", "Develop a clinic portal with patient and doctor dashboards."),
        ("E-Commerce Store", "Create an e-commerce app with product catalog, cart, and order management."),
    ],
)
def test_multi_domain_acceptance_criteria_keep_tiers_strictly_separate(
    title: str, source: str
):
    spans = extract_evidence_spans(source)
    mock_payload = {
        "project_title": title,
        "objective": "",
        "requirements": [
            {
                "status": "confirmed",
                "evidence_id": spans[0].id,
                "category": "Functional",
                "statement": f"{spans[0].text}.",
                "explanation": "Explicit.",
                "client_question": None,
            }
        ],
        "ambiguity_flags": [],
        "unresolved_decisions": [
            {
                "decision": "Module layout and access boundaries",
                "why_it_matters": "Defines navigation and permissions.",
                "suggested_question": "How should modules be organized?",
                "priority": "high",
            }
        ],
        "assumptions": [],
    }
    with patch("app.analyzer.call_ollama", return_value=mock_payload):
        result = analyze_request(source)

    assert any(ac.basis == "explicit" and not ac.requires_confirmation for ac in result.acceptance_criteria)
    assert any(ac.basis == "suggested" and ac.requires_confirmation and ac.evidence_quote is None for ac in result.acceptance_criteria)
    assert all(
        ac.criterion not in result.brief.confirmed_scope
        for ac in result.acceptance_criteria
        if ac.basis == "suggested"
    )
