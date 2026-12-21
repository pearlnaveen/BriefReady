from unittest.mock import patch

import pytest
from pydantic import ValidationError

from app.analyzer import analyze_with_ollama, build_analysis_response
from app.evidence import (
    extract_ambiguity_candidates,
    extract_evidence_spans,
    find_exact_quote,
)
from app.schemas import AnalysisResponse, LLMClassificationOutput, Requirement


SAMPLE_REQUEST = (
    "Build a website where users can upload project documents and search their contents. "
    "The website should allow users to view matching documents."
)


def test_evidence_spans_are_exact_substrings_with_offsets():
    spans = extract_evidence_spans(SAMPLE_REQUEST)
    assert len(spans) >= 2
    for span in spans:
        assert SAMPLE_REQUEST[span.start : span.end] == span.text
        assert span.text in SAMPLE_REQUEST


def test_evidence_extraction_splits_compound_request():
    spans = extract_evidence_spans(SAMPLE_REQUEST)
    texts = [s.text for s in spans]
    assert any("upload project documents" in t for t in texts)
    assert any("search their contents" in t for t in texts)
    assert any("view matching documents" in t for t in texts)


def test_ambiguity_candidates_match_exact_source_casing():
    source = "Build a Modern e-commerce site ASAP with seamless checkout, etc."
    candidates = extract_ambiguity_candidates(source)
    texts = [c.text for c in candidates]
    assert "Modern" in texts
    assert "ASAP" in texts
    assert "seamless" in texts
    assert "etc." in texts
    for c in candidates:
        assert source[c.start : c.end] == c.text


def test_find_exact_quote_recovers_original_casing():
    assert (
        find_exact_quote("Users can upload project documents", SAMPLE_REQUEST)
        == "users can upload project documents"
    )
    assert find_exact_quote("invented requirement text", SAMPLE_REQUEST) is None


def test_requirement_validator_enforces_status_evidence_rules():
    with pytest.raises(ValidationError):
        Requirement(
            id="REQ-001",
            category="Functional",
            statement="Users can upload files.",
            status="confirmed",
            evidence_quote=None,
            explanation="Explicitly requested.",
        )

    with pytest.raises(ValidationError):
        Requirement(
            id="REQ-002",
            category="Functional",
            statement="File size limit.",
            status="missing",
            evidence_quote="upload project documents",
            explanation="Not specified.",
        )


def test_build_analysis_response_binds_ids_and_assembles_outputs():
    spans = extract_evidence_spans(SAMPLE_REQUEST)
    amb_candidates = extract_ambiguity_candidates(SAMPLE_REQUEST)

    llm_output = LLMClassificationOutput.model_validate(
        {
            "project_title": "Project Document Search Website",
            "objective": "Let users upload, search, and view project documents.",
            "requirements": [
                {
                    "evidence_id": spans[0].id,
                    "category": "Functional",
                    "statement": "Users can upload project documents.",
                    "status": "confirmed",
                    "explanation": "Explicitly requested.",
                    "client_question": None,
                },
                {
                    "evidence_id": spans[1].id,
                    "category": "Functional",
                    "statement": "Users can search uploaded document contents.",
                    "status": "confirmed",
                    "explanation": "Explicitly requested.",
                    "client_question": None,
                },
                {
                    "evidence_id": None,
                    "category": "Non-Functional",
                    "statement": "Supported file formats and max upload size are unspecified.",
                    "status": "missing",
                    "explanation": "Not stated in the request.",
                    "client_question": "Which file types and size limits should be supported?",
                },
            ],
            "ambiguity_flags": [],
            "unresolved_decisions": [
                {
                    "decision": "Authentication requirement",
                    "why_it_matters": "Controls access permissions and project security.",
                    "suggested_question": "Do users need to sign in before uploading documents?",
                    "priority": "high",
                }
            ],
            "assumptions": [],
        }
    )

    result, issues, rejected = build_analysis_response(
        llm_output, SAMPLE_REQUEST, spans, amb_candidates
    )

    assert result is not None
    assert issues == []
    assert rejected == 0
    assert result.original_request == SAMPLE_REQUEST
    assert result.requirements[0].evidence_quote == spans[0].text
    assert result.requirements[1].evidence_quote == spans[1].text
    assert result.requirements[2].evidence_quote is None
    assert result.brief.confirmed_scope == [
        "Users can upload project documents.",
        "Users can search uploaded document contents.",
    ]
    assert len(result.deliverables_checklist) == 2
    assert all(item.status == "ready" for item in result.deliverables_checklist)
    assert len(result.client_questions) == 2
    assert result.client_questions[0].priority == "high"
    # Re-validate public response contract
    AnalysisResponse.model_validate(result.model_dump())


def test_analyze_with_ollama_retries_then_drops_unsupported_claim():
    bad_then_partial = [
        {
            "project_title": "Document Portal",
            "objective": "Upload and search project documents.",
            "requirements": [
                {
                    "evidence_id": "E1",
                    "category": "Functional",
                    "statement": "Users can upload project documents.",
                    "status": "confirmed",
                    "explanation": "Explicitly requested.",
                    "client_question": None,
                },
                {
                    "evidence_id": "E99",
                    "category": "Integration",
                    "statement": "Sync with Google Drive.",
                    "status": "confirmed",
                    "explanation": "Hallucinated claim.",
                    "client_question": None,
                },
            ],
            "ambiguity_flags": [],
            "unresolved_decisions": [],
            "assumptions": [],
        },
        {
            "project_title": "Document Portal",
            "objective": "Upload and search project documents.",
            "requirements": [
                {
                    "evidence_id": "E1",
                    "category": "Functional",
                    "statement": "Users can upload project documents.",
                    "status": "confirmed",
                    "explanation": "Explicitly requested.",
                    "client_question": None,
                },
                {
                    "evidence_id": "E99",
                    "category": "Integration",
                    "statement": "Sync with Google Drive.",
                    "status": "confirmed",
                    "explanation": "Still unsupported.",
                    "client_question": None,
                },
            ],
            "ambiguity_flags": [],
            "unresolved_decisions": [],
            "assumptions": [],
        },
    ]

    with patch("app.analyzer.call_ollama", side_effect=bad_then_partial) as mock_call:
        result = analyze_with_ollama(SAMPLE_REQUEST)

    assert mock_call.call_count == 2
    assert len(result.requirements) == 1
    assert result.requirements[0].statement == "Users can upload project documents."
    assert result.requirements[0].evidence_quote in SAMPLE_REQUEST
    assert "1 unsupported claim" in result.analysis_note
