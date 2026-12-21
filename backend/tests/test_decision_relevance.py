from app.analyzer import build_analysis_response
from app.evidence import extract_ambiguity_candidates, extract_evidence_spans
from app.prompts import SYSTEM_INSTRUCTIONS
from app.schemas import AnalysisResponse, LLMClassificationOutput


PORTFOLIO_REQUEST = (
    "Build a modern portfolio website. "
    "Include an About page and a Projects gallery."
)

DOC_UPLOAD_REQUEST = (
    "Build a website where users can upload project documents "
    "and search their contents."
)

ECOMMERCE_REQUEST = (
    "Build an e-commerce website with payment integration "
    "where customers can browse products and place orders."
)


def test_system_prompt_does_not_prime_irrelevant_checklist_terms():
    lower = SYSTEM_INSTRUCTIONS.lower()
    assert "(auth, file limits, target platform, timeline" not in lower
    assert "only if materially required" in lower
    assert "optional nice-to-have" in lower


def test_portfolio_filters_irrelevant_file_limits_and_payment_decisions():
    spans = extract_evidence_spans(PORTFOLIO_REQUEST)
    ambs = extract_ambiguity_candidates(PORTFOLIO_REQUEST)

    llm_out = LLMClassificationOutput.model_validate(
        {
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
                {
                    "status": "missing",
                    "evidence_id": None,
                    "category": "Non-Functional",
                    "statement": "File limits and supported upload formats are not specified.",
                    "explanation": "Generic checklist item.",
                    "client_question": "What file upload limits should apply?",
                },
                {
                    "status": "missing",
                    "evidence_id": None,
                    "category": "Design",
                    "statement": "Visual style and brand colors are not specified.",
                    "explanation": "Needed to design the portfolio.",
                    "client_question": "What visual style or brand colors should be used?",
                },
            ],
            "ambiguity_flags": [
                {
                    "evidence_id": "A1",
                    "term": "modern",
                    "why_unclear": "Subjective design descriptor.",
                    "clarification_needed": "Share 2-3 reference websites matching your style.",
                }
            ],
            "unresolved_decisions": [
                {
                    "decision": "File limits",
                    "why_it_matters": "Determines storage capacity.",
                    "suggested_question": "What maximum file upload size should be allowed?",
                    "priority": "medium",
                },
                {
                    "decision": "Payment gateway provider",
                    "why_it_matters": "Handles checkout payments.",
                    "suggested_question": "Which payment provider should we integrate?",
                    "priority": "high",
                },
                {
                    "decision": "Content source for About and Projects pages",
                    "why_it_matters": "Determines who provides copy and project media.",
                    "suggested_question": "Will you supply the text and images for the About and Projects pages?",
                    "priority": "high",
                },
            ],
            "assumptions": [],
        }
    )

    result, issues, rejected = build_analysis_response(
        llm_out, PORTFOLIO_REQUEST, spans, ambs
    )

    assert result is not None
    assert issues == []
    assert rejected == 0

    req_statements = [r.statement.lower() for r in result.requirements]
    assert not any("file limits" in s for s in req_statements)
    assert any("visual style" in s for s in req_statements)

    dec_names = [d.decision.lower() for d in result.unresolved_decisions]
    assert "file limits" not in dec_names
    assert "payment gateway provider" not in dec_names
    assert any("content source" in d for d in dec_names)

    # Confirm strict evidence and contract integrity remain untouched
    AnalysisResponse.model_validate(result.model_dump())
    assert result.requirements[0].evidence_quote == spans[0].text
    assert result.requirements[1].evidence_quote == spans[1].text
    assert result.ambiguity_flags[0].evidence_quote == "modern"


def test_document_upload_request_preserves_file_limit_decisions():
    spans = extract_evidence_spans(DOC_UPLOAD_REQUEST)
    ambs = extract_ambiguity_candidates(DOC_UPLOAD_REQUEST)

    llm_out = LLMClassificationOutput.model_validate(
        {
            "project_title": "Document Upload Portal",
            "objective": "Upload and search project documents.",
            "requirements": [
                {
                    "status": "confirmed",
                    "evidence_id": "E1",
                    "category": "Functional",
                    "statement": "Users can upload and search project documents.",
                    "explanation": "Explicitly requested.",
                }
            ],
            "unresolved_decisions": [
                {
                    "decision": "Maximum file upload size and file formats",
                    "why_it_matters": "Impacts storage and search indexing.",
                    "suggested_question": "Which file formats and maximum upload size should be supported?",
                    "priority": "high",
                }
            ],
        }
    )

    result, issues, _ = build_analysis_response(
        llm_out, DOC_UPLOAD_REQUEST, spans, ambs
    )
    assert result is not None
    assert issues == []
    assert len(result.unresolved_decisions) == 1
    assert "file upload size" in result.unresolved_decisions[0].decision.lower()


def test_ecommerce_request_preserves_payment_decisions():
    spans = extract_evidence_spans(ECOMMERCE_REQUEST)
    ambs = extract_ambiguity_candidates(ECOMMERCE_REQUEST)

    llm_out = LLMClassificationOutput.model_validate(
        {
            "project_title": "E-Commerce Store",
            "objective": "Browse products and accept payments.",
            "requirements": [
                {
                    "status": "confirmed",
                    "evidence_id": "E1",
                    "category": "Functional",
                    "statement": "E-commerce site with payment integration.",
                    "explanation": "Explicitly requested.",
                }
            ],
            "unresolved_decisions": [
                {
                    "decision": "Payment gateway provider",
                    "why_it_matters": "Determines checkout integration.",
                    "suggested_question": "Which payment gateway should be integrated?",
                    "priority": "high",
                }
            ],
        }
    )

    result, issues, _ = build_analysis_response(
        llm_out, ECOMMERCE_REQUEST, spans, ambs
    )
    assert result is not None
    assert issues == []
    assert len(result.unresolved_decisions) == 1
    assert "payment gateway" in result.unresolved_decisions[0].decision.lower()
