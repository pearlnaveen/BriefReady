import pytest
from pydantic import ValidationError
from app.schemas import AnalyzeRequest, AnalysisResponse


def base_payload(quote="Build a website"):
    return {
        "original_request": "Build a website for customers.",
        "requirements": [{"id": "R1", "category": "deliverable", "statement": "Build a website", "status": "confirmed", "evidence_quote": quote, "explanation": "Explicitly requested"}],
        "ambiguity_flags": [], "unresolved_decisions": [],
        "brief": {"project_title": "Website", "objective": "Build a website", "scope_summary": "Build a website", "confirmed_scope": ["Build a website"], "unresolved_fields": [], "assumptions": []},
        "deliverables_checklist": [], "client_questions": []
    }


def test_request_minimum_length():
    with pytest.raises(ValidationError):
        AnalyzeRequest(request_text="too short")


def test_exact_evidence_is_accepted():
    assert AnalysisResponse.model_validate(base_payload()).requirements[0].status == "confirmed"


def test_non_verbatim_evidence_is_rejected():
    with pytest.raises(ValidationError):
        AnalysisResponse.model_validate(base_payload("Create a website"))
