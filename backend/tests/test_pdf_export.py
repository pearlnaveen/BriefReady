from fastapi.testclient import TestClient

from app.main import app
from app.pdf_export import build_pdf_filename, generate_brief_pdf
from app.schemas import ExportPdfRequest


client = TestClient(app)


def _sample_payload(**overrides) -> dict:
    base = {
        "original_request": (
            "Build a modern e-commerce website quickly with payment integration "
            "for B2B & B2C teams (<beta>)."
        ),
        "brief": {
            "project_title": "Modern E-Commerce & B2B Store",
            "objective": "Launch a storefront with product browsing and payments.",
            "scope_summary": "Build storefront and integrate payment processing.",
            "confirmed_scope": [
                "Customers can browse products and place orders.",
                "Payment integration for checkout.",
            ],
            "unresolved_fields": [
                "Payment provider selection.",
                "Target launch date.",
            ],
            "assumptions": [],
        },
        "requirements": [
            {
                "id": "REQ-001",
                "category": "Functional",
                "statement": "Customers can browse products and place orders.",
                "status": "confirmed",
                "evidence_quote": "payment integration for B2B & B2C teams (<beta>)",
                "explanation": "Explicitly requested.",
                "client_question": None,
            },
            {
                "id": "REQ-002",
                "category": "Timeline",
                "statement": "Target launch timeline is vague ('quickly').",
                "status": "unclear",
                "evidence_quote": "quickly",
                "explanation": "No target date specified.",
                "client_question": "What target launch date do you need?",
            },
            {
                "id": "REQ-003",
                "category": "Integration",
                "statement": "Payment gateway provider is unspecified.",
                "status": "missing",
                "evidence_quote": None,
                "explanation": "Not mentioned in request.",
                "client_question": "Which payment provider should be integrated?",
            },
        ],
        "ambiguity_flags": [
            {
                "term": "modern",
                "evidence_quote": "modern",
                "why_unclear": "Subjective design descriptor.",
                "clarification_needed": "Share 2–3 reference sites matching your preferred style.",
            }
        ],
        "unresolved_decisions": [
            {
                "decision": "Payment gateway provider",
                "why_it_matters": "Determines fees, API integration, and compliance.",
                "suggested_question": "Do you prefer Stripe, Razorpay, or another provider?",
                "priority": "high",
            }
        ],
        "deliverables_checklist": [
            {
                "id": "CHK-001",
                "item": "Storefront & checkout flow",
                "detail": "Browse products and place orders.",
                "status": "ready",
                "source_requirement_id": "REQ-001",
            },
            {
                "id": "CHK-002",
                "item": "Launch schedule",
                "detail": "Clarify what 'quickly' means.",
                "status": "to_confirm",
                "source_requirement_id": "REQ-002",
            },
        ],
        "completed_checklist_ids": ["CHK-001"],
        "client_questions": [
            {
                "id": "Q-001",
                "question": "Which payment provider should be integrated?",
                "reason": "Blocks checkout integration.",
                "priority": "high",
            }
        ],
        "analysis_note": "AI-generated draft. Review and confirm all details with the client.",
        "edited": True,
    }
    base.update(overrides)
    return base


def test_build_pdf_filename_sanitizes_special_chars():
    assert (
        build_pdf_filename("Modern E-Commerce & B2B / Store!")
        == "briefready-modern-e-commerce-b2b-store-brief.pdf"
    )
    assert build_pdf_filename("   ") == "briefready-project-brief.pdf"


def test_generate_brief_pdf_returns_valid_pdf_bytes():
    payload = ExportPdfRequest.model_validate(_sample_payload())
    pdf_bytes = generate_brief_pdf(payload)
    assert pdf_bytes.startswith(b"%PDF-")
    assert b"%%EOF" in pdf_bytes
    assert len(pdf_bytes) > 1500


def test_generate_brief_pdf_handles_empty_optional_sections():
    payload = ExportPdfRequest.model_validate(
        _sample_payload(
            ambiguity_flags=[],
            unresolved_decisions=[],
            deliverables_checklist=[],
            completed_checklist_ids=[],
            client_questions=[],
            edited=False,
        )
    )
    pdf_bytes = generate_brief_pdf(payload)
    assert pdf_bytes.startswith(b"%PDF-")
    assert b"%%EOF" in pdf_bytes


def test_generate_brief_pdf_handles_xml_and_unicode_characters():
    payload = ExportPdfRequest.model_validate(
        _sample_payload(
            original_request="Build <script>alert('&')</script> dashboard ✓ — “fast” → ASAP",
            brief={
                "project_title": "R&D <Alpha> Dashboard ✓",
                "objective": "Support A < B & C > D metrics…",
                "scope_summary": "Display KPIs & trends — real-time.",
                "confirmed_scope": ["KPIs & charts (<beta>)"],
                "unresolved_fields": ["Hosting & SLA → TBD"],
                "assumptions": ["None — confirm with client"],
            },
        )
    )
    pdf_bytes = generate_brief_pdf(payload)
    assert pdf_bytes.startswith(b"%PDF-")


def test_export_pdf_endpoint_returns_downloadable_pdf():
    response = client.post("/api/export/pdf", json=_sample_payload())
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert "attachment; filename=" in response.headers["content-disposition"]
    assert response.headers["content-disposition"].endswith('.pdf"')
    assert response.content.startswith(b"%PDF-")
