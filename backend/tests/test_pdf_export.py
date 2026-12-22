import base64
import copy
import re
import zlib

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


def _decode_pdf_stream(raw: bytes) -> bytes:
    """Decode ReportLab streams (ASCII85Decode + FlateDecode, FlateDecode, or raw)."""
    data = raw.strip()
    if data.endswith(b"~>"):
        a85_input = data if data.startswith(b"<~") else b"<~" + data
        try:
            data = base64.a85decode(a85_input, adobe=True)
        except ValueError:
            pass
    try:
        return zlib.decompress(data)
    except zlib.error:
        return data


def _unescape_pdf_literal(value: str) -> str:
    """Unescape PDF literal string escapes including octal codes."""
    simple = {
        "n": "\n",
        "r": "\r",
        "t": "\t",
        "b": "\b",
        "f": "\f",
        "(": "(",
        ")": ")",
        "\\": "\\",
    }

    def _replace(match: re.Match[str]) -> str:
        token = match.group(1)
        if token in simple:
            return simple[token]
        if token.startswith(("\r\n", "\n", "\r")):
            return ""
        if token.isdigit():
            return chr(int(token, 8))
        return token

    return re.sub(r"\\([0-7]{1,3}|\r\n|\n|\r|[nrtbf()\\])", _replace, value)


def _extract_pdf_text(pdf_bytes: bytes) -> str:
    """
    Extract visible text from ReportLab-generated PDF content streams using
    stdlib only (handles ReportLab's default ASCII85Decode + FlateDecode filter
    and `~>endstream` delimiters without trailing newlines).
    """
    chunks: list[str] = []
    for match in re.finditer(rb"stream(?:\r\n|\n)(.*?)(?:\r\n|\n)?endstream", pdf_bytes, re.DOTALL):
        decoded = _decode_pdf_stream(match.group(1)).decode("latin-1", errors="ignore")
        if "BT" not in decoded or "ET" not in decoded:
            continue
        for block in re.findall(r"\bBT\b(.*?)\bET\b", decoded, re.DOTALL):
            # Extract single-string Tj calls and kerning TJ arrays inside each text block.
            for tj_match in re.finditer(
                r"\(((?:\\.|[^\\()])*)\)\s*Tj|\[((?:\s*(?:\((?:\\.|[^\\()])*\)|-?\d+(?:\.\d+)?))*)\s*\]\s*TJ",
                block,
                re.DOTALL,
            ):
                if tj_match.group(1) is not None:
                    chunks.append(_unescape_pdf_literal(tj_match.group(1)))
                elif tj_match.group(2) is not None:
                    parts = [
                        _unescape_pdf_literal(s)
                        for s in re.findall(r"\(((?:\\.|[^\\()])*)\)", tj_match.group(2))
                    ]
                    if parts:
                        chunks.append("".join(parts))
    return re.sub(r"\s+", " ", " ".join(chunks)).strip()


def test_export_pdf_endpoint_returns_downloadable_pdf():
    response = client.post("/api/export/pdf", json=_sample_payload())
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert "attachment; filename=" in response.headers["content-disposition"]
    assert response.headers["content-disposition"].endswith('.pdf"')
    assert response.content.startswith(b"%PDF-")


def test_pdf_without_clarification_responses_is_backward_compatible():
    raw = _sample_payload()
    assert "clarification_responses" not in raw
    payload = ExportPdfRequest.model_validate(raw)
    assert payload.clarification_responses == []
    pdf_bytes = generate_brief_pdf(payload)
    assert pdf_bytes.startswith(b"%PDF-")
    assert b"%%EOF" in pdf_bytes
    text = _extract_pdf_text(pdf_bytes)
    assert "Deliverables Checklist" in text
    assert "Client Clarification Responses" not in text

    response = client.post("/api/export/pdf", json=raw)
    assert response.status_code == 200
    assert response.content.startswith(b"%PDF-")


def test_pdf_with_empty_clarification_responses_omits_section():
    payload = ExportPdfRequest.model_validate(
        _sample_payload(clarification_responses=[])
    )
    pdf_bytes = generate_brief_pdf(payload)
    assert pdf_bytes.startswith(b"%PDF-")
    text = _extract_pdf_text(pdf_bytes)
    assert "Deliverables Checklist" in text
    assert "Client Clarification Responses" not in text


def test_pdf_with_resolved_clarification_response_includes_section_and_disclaimer():
    raw = _sample_payload(
        clarification_responses=[
            {
                "decision_id": "dec-a1b2c3d4",
                "question": "Do you prefer Stripe, Razorpay, or another provider?",
                "answer": "Use Stripe for international checkout.",
                "status": "resolved",
                "updated_at": "2026-12-22T10:30:00Z",
            }
        ]
    )
    snapshot = copy.deepcopy(raw)
    payload = ExportPdfRequest.model_validate(raw)
    pdf_bytes = generate_brief_pdf(payload)
    assert pdf_bytes.startswith(b"%PDF-")
    text = _extract_pdf_text(pdf_bytes)

    assert "Client Clarification Responses" in text
    assert "not AI-verified evidence" in text
    assert "dec-a1b2c3d4" in text
    assert "RESOLVED" in text
    assert "Use Stripe for international checkout." in text
    assert "2026-12-22 10:30 UTC" in text
    # Original AI-verified evidence and payload remain completely unchanged.
    assert "payment integration for B2B & B2C teams" in text
    assert raw == snapshot

    response = client.post("/api/export/pdf", json=raw)
    assert response.status_code == 200
    assert response.content.startswith(b"%PDF-")


def test_pdf_with_multiple_clarification_responses_and_blank_resolved_guard():
    payload = ExportPdfRequest.model_validate(
        _sample_payload(
            clarification_responses=[
                {
                    "decision_id": "dec-00000001",
                    "question": "Which payment provider?",
                    "answer": "Stripe & Razorpay <beta> ✓",
                    "status": "resolved",
                    "updated_at": "2026-12-22T09:00:00+00:00",
                },
                {
                    "decision_id": "dec-00000002",
                    "question": "What target launch date?",
                    "answer": "Q2 2027",
                    "status": "pending",
                    "updated_at": None,
                },
                {
                    "decision_id": "dec-00000003",
                    "question": "Who manages refunds?",
                    "answer": "   ",
                    "status": "resolved",
                    "updated_at": "not-a-date",
                },
            ]
        )
    )
    pdf_bytes = generate_brief_pdf(payload)
    assert pdf_bytes.startswith(b"%PDF-")
    text = _extract_pdf_text(pdf_bytes)
    assert "dec-00000001" in text
    assert "dec-00000002" in text
    assert "dec-00000003" in text
    assert "No client answer recorded yet." in text
    assert "RESOLVED" in text
    assert "PENDING" in text


def test_pdf_with_long_clarification_answers_paginates_cleanly():
    long_answer = " ".join(
        [
            "Clients require automated invoice generation, webhook retries, "
            "multi-currency tax handling, and regional compliance reporting."
        ]
        * 55
    )
    payload = ExportPdfRequest.model_validate(
        _sample_payload(
            clarification_responses=[
                {
                    "decision_id": f"dec-long-{idx}",
                    "question": f"Clarification question #{idx} with detailed scope expectations?",
                    "answer": long_answer,
                    "status": "resolved" if idx % 2 == 0 else "pending",
                    "updated_at": "2026-12-22T12:00:00Z",
                }
                for idx in range(1, 5)
            ]
        )
    )
    pdf_bytes = generate_brief_pdf(payload)
    assert pdf_bytes.startswith(b"%PDF-")
    assert b"%%EOF" in pdf_bytes
    text = _extract_pdf_text(pdf_bytes)
    assert "Page 1 of " in text
    assert "Page 2 of " in text
    assert "cont." in text
    assert "dec-long-4" in text


def test_pdf_checklist_separates_spec_status_from_completion_progress():
    payload = ExportPdfRequest.model_validate(
        _sample_payload(completed_checklist_ids=["CHK-001"])
    )
    pdf_bytes = generate_brief_pdf(payload)
    assert pdf_bytes.startswith(b"%PDF-")
    text = _extract_pdf_text(pdf_bytes)

    # New unambiguous labels replace READY / TO CONFIRM in the checklist table.
    assert "Confirmed scope" in text
    assert "Needs confirmation" in text
    assert "Completed" in text
    assert "Not started" in text
    assert "Status guide:" in text
    assert "ID / Spec Status" in text
    assert "1/2" in text
    # Legacy misleading uppercase READY/TO CONFIRM badges must not appear.
    assert re.search(r"\bREADY\b", text) is None
    assert "TO CONFIRM" not in text
    assert "ID / Status" not in text
