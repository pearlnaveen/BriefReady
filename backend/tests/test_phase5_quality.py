from io import BytesIO

import pytest
from reportlab.platypus import KeepTogether, Paragraph

from app.analyzer import (
    build_analysis_response,
    build_brief,
    build_client_questions,
    format_scope_summary,
    merge_review_decisions,
)
from app.evidence import (
    extract_ambiguity_candidates,
    extract_evidence_spans,
)
from app.pdf_export import _append_section_with_table, _styles, generate_brief_pdf
from app.schemas import (
    AmbiguityFlag,
    AnalysisResponse,
    ExportPdfRequest,
    LLMClassificationOutput,
    LLMDecisionReviewOutput,
    Requirement,
    UnresolvedDecision,
)


PORTFOLIO_INPUT = (
    "Build a personal portfolio website with an About page and a Projects gallery."
)


def test_scope_summary_joins_include_clauses_naturally():
    summary = format_scope_summary(
        [
            "Build a personal portfolio website.",
            "Include an About page and a Projects gallery.",
        ]
    )
    assert (
        summary
        == "Build a personal portfolio website. Additional confirmed scope includes an About page and a Projects gallery."
    )
    assert "that includes" not in summary.lower()


def test_scope_summary_handles_three_include_clauses_and_punctuation():
    summary = format_scope_summary(
        [
            "Build a personal portfolio website",
            "Include an About page",
            "Include a Projects gallery",
        ]
    )
    assert (
        summary
        == "Build a personal portfolio website. Additional confirmed scope includes an About page and a Projects gallery."
    )

    three = format_scope_summary(
        [
            "Build a website",
            "Include an About page",
            "Include a Projects gallery",
            "Include a Blog section",
        ]
    )
    assert (
        three
        == "Build a website. Additional confirmed scope includes an About page, a Projects gallery, and a Blog section."
    )


def test_scope_summary_preserves_acronyms_and_deduplicates():
    summary = format_scope_summary(
        [
            "Build a web app",
            "Include API documentation",
            "Include API documentation.",
        ]
    )
    assert summary == "Build a web app. Additional confirmed scope includes API documentation."


def test_scope_summary_separates_independent_sentences_with_periods():
    summary = format_scope_summary(
        [
            "Users can upload project documents",
            "Users can search document contents",
            "Users can view matching documents",
        ]
    )
    assert (
        summary
        == "Users can upload project documents. Users can search document contents. Users can view matching documents."
    )


def test_scope_summary_empty_confirmed_scope():
    assert "No confirmed scope items" in format_scope_summary([])


def test_brief_avoids_identical_objective_and_single_scope_summary():
    llm_out = LLMClassificationOutput.model_validate(
        {
            "project_title": "Portfolio",
            "objective": "Build a personal portfolio website.",
            "requirements": [],
        }
    )
    reqs = [
        Requirement(
            id="REQ-001",
            category="Functional",
            statement="Build a personal portfolio website.",
            status="confirmed",
            evidence_quote="Build a personal portfolio website",
            explanation="Explicitly requested.",
        )
    ]
    brief = build_brief(llm_out, reqs, [])
    assert brief.objective != brief.scope_summary
    assert brief.scope_summary == "Build a personal portfolio website."


def test_portfolio_input_derives_relevant_missing_decisions_when_llm_omits_them():
    from app.analyzer import _build_evidence_map

    spans = extract_evidence_spans(PORTFOLIO_INPUT)
    ambs = extract_ambiguity_candidates(PORTFOLIO_INPUT)
    evidence_map = _build_evidence_map(spans, ambs)

    llm_out = LLMClassificationOutput.model_validate(
        {
            "project_title": "Personal Portfolio Website",
            "objective": "Create an online presence to present personal background and projects.",
            "requirements": [
                {
                    "status": "confirmed",
                    "evidence_id": spans[0].id,
                    "category": "Functional",
                    "statement": "Build a personal portfolio website.",
                    "explanation": "Explicitly requested.",
                    "client_question": None,
                },
                {
                    "status": "confirmed",
                    "evidence_id": spans[-1].id,
                    "category": "Functional",
                    "statement": "Include an About page and a Projects gallery.",
                    "explanation": "Explicitly requested.",
                    "client_question": None,
                },
            ],
            "ambiguity_flags": [],
            "unresolved_decisions": [],
            "assumptions": [],
        }
    )

    base_result, issues, rejected = build_analysis_response(
        llm_out, PORTFOLIO_INPUT, spans, ambs
    )
    assert base_result is not None
    assert issues == []
    assert rejected == 0
    assert base_result.unresolved_decisions == []

    # Domain-agnostic second-pass review supplies relevant decisions without touching confirmed scope.
    review_out = LLMDecisionReviewOutput.model_validate(
        {
            "unresolved_decisions": [
                {
                    "decision": "Target audience",
                    "why_it_matters": "Shapes tone and project emphasis.",
                    "suggested_question": "Who is the primary audience for this portfolio?",
                    "priority": "high",
                },
                {
                    "decision": "About page content",
                    "why_it_matters": "Defines layout and media needs.",
                    "suggested_question": "What content should appear on the About page?",
                    "priority": "high",
                },
                {
                    "decision": "Project details and metadata",
                    "why_it_matters": "Defines gallery cards and detail pages.",
                    "suggested_question": "What details should each project entry include?",
                    "priority": "high",
                },
                {
                    "decision": "Contact functionality",
                    "why_it_matters": "Determines whether form handling is needed.",
                    "suggested_question": "Should visitors have a contact form or email link?",
                    "priority": "medium",
                },
                {
                    "decision": "Design direction",
                    "why_it_matters": "Guides typography and color choices.",
                    "suggested_question": "Do you have preferred colors or design references?",
                    "priority": "medium",
                },
                {
                    "decision": "File upload limits",
                    "why_it_matters": "Irrelevant for a static portfolio.",
                    "suggested_question": "What maximum file upload size should apply?",
                    "priority": "low",
                },
            ]
        }
    )
    result, added, filtered = merge_review_decisions(
        base_result, review_out, PORTFOLIO_INPUT, evidence_map
    )
    assert added == 5
    assert filtered == 1

    # Scope summary formatted neutrally without false parent-child attachment
    assert (
        result.brief.scope_summary
        == "Build a personal portfolio website. Additional confirmed scope includes an About page and a Projects gallery."
    )
    assert "that includes" not in result.brief.scope_summary.lower()

    # Confirmed scope strictly retains ONLY explicitly confirmed items
    assert len(result.brief.confirmed_scope) == 2
    assert len(result.deliverables_checklist) == 2
    for req in result.requirements:
        assert req.status == "confirmed"
        assert req.evidence_quote in PORTFOLIO_INPUT

    # Relevant missing decisions and questions are generated separately from confirmed scope
    decision_names = {d.decision for d in result.unresolved_decisions}
    assert "Target audience" in decision_names
    assert "About page content" in decision_names
    assert "Project details and metadata" in decision_names
    assert "Contact functionality" in decision_names
    assert "Design direction" in decision_names
    assert len(result.client_questions) == 5

    # None of the inferred decisions leak into confirmed_scope or checklist
    for name in decision_names:
        assert name not in result.brief.confirmed_scope
        assert name in result.brief.unresolved_fields
        assert all(name.lower() not in c.item.lower() for c in result.deliverables_checklist)

    # No irrelevant upload/payment questions
    combined_q = " ".join(q.question.lower() for q in result.client_questions)
    assert "upload" not in combined_q
    assert "payment" not in combined_q

    AnalysisResponse.model_validate(result.model_dump())


def test_portfolio_skips_decisions_already_answered_in_request():
    detailed_portfolio = (
        "Build a minimal dark theme personal portfolio website for recruiters "
        "with an About page showing my bio and resume, a Projects gallery with "
        "case study links and tech stack, and a contact form."
    )
    spans = extract_evidence_spans(detailed_portfolio)
    ambs = extract_ambiguity_candidates(detailed_portfolio)

    llm_out = LLMClassificationOutput.model_validate(
        {
            "project_title": "Portfolio",
            "objective": "Portfolio for recruiters.",
            "requirements": [
                {
                    "status": "confirmed",
                    "evidence_id": spans[0].id,
                    "category": "Functional",
                    "statement": "Build a personal portfolio website.",
                    "explanation": "Explicitly requested.",
                }
            ],
            "unresolved_decisions": [],
        }
    )

    result, issues, _ = build_analysis_response(
        llm_out, detailed_portfolio, spans, ambs
    )
    assert result is not None
    assert issues == []
    assert result.unresolved_decisions == []
    assert result.client_questions == []


def test_portfolio_rules_do_not_fire_on_other_domains():
    booking_source = "Build an online booking platform for a dental clinic."
    spans = extract_evidence_spans(booking_source)
    ambs = extract_ambiguity_candidates(booking_source)

    llm_out = LLMClassificationOutput.model_validate(
        {
            "project_title": "Dental Booking",
            "objective": "Book dental appointments online.",
            "requirements": [
                {
                    "status": "confirmed",
                    "evidence_id": spans[0].id,
                    "category": "Functional",
                    "statement": "Build an online booking platform for a dental clinic.",
                    "explanation": "Explicitly requested.",
                }
            ],
            "unresolved_decisions": [],
        }
    )

    result, issues, _ = build_analysis_response(
        llm_out, booking_source, spans, ambs
    )
    assert result is not None
    assert issues == []
    assert result.unresolved_decisions == []


def test_question_deduplication_ignores_trailing_punctuation_and_case():
    questions = build_client_questions(
        requirements=[
            Requirement(
                id="REQ-001",
                category="Design",
                statement="Visual style unclear.",
                status="unclear",
                evidence_quote="modern",
                explanation="Subjective.",
                client_question="What visual style do you prefer?",
            )
        ],
        ambiguity_flags=[
            AmbiguityFlag(
                term="modern",
                evidence_quote="modern",
                why_unclear="Subjective.",
                clarification_needed="what visual style do you prefer",
            )
        ],
        unresolved_decisions=[
            UnresolvedDecision(
                decision="Visual style",
                why_it_matters="Defines UI look.",
                suggested_question="What visual style do you prefer?! ",
                priority="high",
            )
        ],
    )
    assert len(questions) == 1
    assert questions[0].priority == "high"


def test_pdf_styles_and_section_tables_prevent_orphan_headings():
    styles = _styles()
    assert styles["section"].keepWithNext is True
    assert styles["label"].keepWithNext is True

    # Short table (<= 6 data rows): heading + HR + whole table kept together
    short_rows = [[Paragraph("Col", styles["th"])]] + [
        [Paragraph(f"Row {i}", styles["body"])] for i in range(3)
    ]
    short_story: list = []
    _append_section_with_table(
        short_story,
        "Deliverables Checklist",
        short_rows,
        [200],
        [],
        None,
        styles,
    )
    assert len(short_story) == 1
    assert isinstance(short_story[0], KeepTogether)

    # Long table (> 6 data rows): heading + HR + header+row1 kept together, rest flows
    long_rows = [[Paragraph("Col", styles["th"])]] + [
        [Paragraph(f"Row {i}", styles["body"])] for i in range(10)
    ]
    long_story: list = []
    _append_section_with_table(
        long_story,
        "Deliverables Checklist",
        long_rows,
        [200],
        [],
        {1: (0, styles["body"].textColor), 8: (0, styles["body"].textColor)},
        styles,
    )
    assert isinstance(long_story[0], KeepTogether)
    assert len(long_story) == 3


def test_pdf_portfolio_and_multipage_layout_validity():
    spans = extract_evidence_spans(PORTFOLIO_INPUT)
    checklist = [
        {
            "id": f"CHK-{i:03d}",
            "item": f"Deliverable item {i}",
            "detail": "Detailed specification explaining what needs to be built and verified.",
            "status": "ready" if i % 2 == 1 else "to_confirm",
            "source_requirement_id": "REQ-001",
        }
        for i in range(1, 13)
    ]
    questions = [
        {
            "id": f"Q-{i:03d}",
            "question": f"Clarification question {i} for the client?",
            "reason": "Defines scope and prevents rework during implementation.",
            "priority": "high" if i <= 3 else "medium",
        }
        for i in range(1, 9)
    ]

    payload = ExportPdfRequest.model_validate(
        {
            "original_request": PORTFOLIO_INPUT,
            "brief": {
                "project_title": "Personal Portfolio Website",
                "objective": "Showcase personal background and completed projects online.",
                "scope_summary": "Build a personal portfolio website. Additional confirmed scope includes an About page and a Projects gallery.",
                "confirmed_scope": [
                    "Build a personal portfolio website.",
                    "Include an About page and a Projects gallery.",
                ],
                "unresolved_fields": [
                    "Target audience",
                    "About page content",
                    "Project details and metadata",
                    "Contact functionality",
                    "Design direction",
                ],
                "assumptions": [],
            },
            "requirements": [
                {
                    "id": "REQ-001",
                    "category": "Functional",
                    "statement": "Build a personal portfolio website.",
                    "status": "confirmed",
                    "evidence_quote": spans[0].text,
                    "explanation": "Explicitly requested.",
                    "client_question": None,
                }
            ],
            "ambiguity_flags": [],
            "unresolved_decisions": [],
            "deliverables_checklist": checklist,
            "completed_checklist_ids": ["CHK-001", "CHK-003"],
            "client_questions": questions,
            "edited": False,
        }
    )

    pdf_bytes = generate_brief_pdf(payload)
    assert pdf_bytes.startswith(b"%PDF-")
    assert b"%%EOF" in pdf_bytes

    # If pypdf is available, verify text extraction & zero orphaned checklist heading.
    try:
        from pypdf import PdfReader
    except ImportError:
        pytest.skip("pypdf not installed in this environment")

    reader = PdfReader(BytesIO(pdf_bytes))
    assert len(reader.pages) >= 1
    page_texts = [(page.extract_text() or "") for page in reader.pages]

    # No blank pages
    assert all(text.strip() for text in page_texts)

    # Page where Deliverables Checklist heading appears MUST also contain CHK-001
    chk_pages = [i for i, t in enumerate(page_texts) if "Deliverables Checklist" in t]
    assert len(chk_pages) == 1
    assert "CHK-001" in page_texts[chk_pages[0]]

    # All checklist items and questions appear across the PDF
    full_text = "\n".join(page_texts)
    for i in range(1, 13):
        assert f"CHK-{i:03d}" in full_text
    for i in range(1, 9):
        assert f"Q-{i:03d}" in full_text
    assert f"Page {len(reader.pages)} of {len(reader.pages)}" in full_text
