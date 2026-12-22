from unittest.mock import patch

from app.analyzer import (
    _build_evidence_map,
    analyze_request,
    format_scope_summary,
    validate_analysis_response,
)
from app.evidence import (
    extract_ambiguity_candidates,
    extract_evidence_spans,
    verify_evidence_span,
)


def test_portfolio_regression_input_preserves_coordinated_components():
    source = (
        "Build a personal portfolio website with an About page and a Projects gallery."
    )
    spans = extract_evidence_spans(source)
    assert len(spans) == 1
    assert spans[0].id == "E1"
    assert (
        spans[0].text
        == "Build a personal portfolio website with an About page and a Projects gallery"
    )
    assert verify_evidence_span(source, spans[0])

    # Even if two separate confirmed requirements are returned, summary must NOT nest them.
    summary = format_scope_summary(
        [
            "Build a personal portfolio website with an About page.",
            "Include a Projects gallery.",
        ]
    )
    assert "about page that includes" not in summary.lower()
    assert "that includes" not in summary.lower()
    assert (
        summary
        == "Build a personal portfolio website with an About page. Additional confirmed scope includes a Projects gallery."
    )


def test_website_with_multiple_sibling_components_stays_unsplit():
    source = (
        "Build a company website with a Home page, a Services overview, and a Contact page."
    )
    spans = extract_evidence_spans(source)
    assert len(spans) == 1
    assert spans[0].text == source.rstrip(".")
    assert verify_evidence_span(source, spans[0])


def test_application_with_billing_analytics_reporting_and_user_management():
    source = (
        "Develop an application with billing, analytics, reporting, and user management."
    )
    spans = extract_evidence_spans(source)
    assert len(spans) == 1
    assert spans[0].text == source.rstrip(".")
    assert verify_evidence_span(source, spans[0])


def test_portal_with_search_and_filters_stays_unsplit():
    source = "Build a customer portal with advanced search and interactive filters."
    spans = extract_evidence_spans(source)
    assert len(spans) == 1
    assert spans[0].text == source.rstrip(".")
    assert verify_evidence_span(source, spans[0])


def test_independent_clauses_with_separate_subjects_and_actions_still_split():
    source = "Patients can book visits and clinics can manage schedules."
    spans = extract_evidence_spans(source)
    assert [s.text for s in spans] == [
        "Patients can book visits",
        "clinics can manage schedules",
    ]
    for span in spans:
        assert verify_evidence_span(source, span)


def test_independent_imperative_requirements_split_cleanly():
    source = "Build a website. Include authentication and add payment processing."
    spans = extract_evidence_spans(source)
    assert [s.text for s in spans] == [
        "Build a website",
        "Include authentication",
        "add payment processing",
    ]
    for span in spans:
        assert verify_evidence_span(source, span)


def test_mixed_coordinated_np_and_independent_clause_splits_only_clause():
    source = (
        "Build a website with an About page and a Projects gallery, "
        "and admins can edit content."
    )
    spans = extract_evidence_spans(source)
    assert [s.text for s in spans] == [
        "Build a website with an About page and a Projects gallery",
        "admins can edit content",
    ]
    for span in spans:
        assert verify_evidence_span(source, span)


def test_multiple_include_statements_remain_peers_in_scope_summary():
    summary = format_scope_summary(
        [
            "Build a SaaS dashboard with team workspaces.",
            "Include billing management.",
            "Include usage analytics.",
            "Include audit logs.",
        ]
    )
    assert "that includes" not in summary.lower()
    assert (
        summary
        == "Build a SaaS dashboard with team workspaces. Additional confirmed scope includes billing management, usage analytics, and audit logs."
    )


def test_single_and_empty_confirmed_scope_behavior():
    assert (
        format_scope_summary(["Build a healthcare booking portal"])
        == "Build a healthcare booking portal."
    )
    assert (
        "No confirmed scope items"
        in format_scope_summary([])
    )


def test_validation_rejects_synthetic_nested_scope_summary():
    source = (
        "Build a personal portfolio website with an About page and a Projects gallery."
    )
    mock_payload = {
        "project_title": "Portfolio Website",
        "objective": "Showcase background and work online.",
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

    spans = extract_evidence_spans(source)
    ambs = extract_ambiguity_candidates(source)
    evidence_map = _build_evidence_map(spans, ambs)

    # Valid deterministic neutral output passes cleanly.
    assert "that includes" not in result.brief.scope_summary.lower()
    assert validate_analysis_response(result, source, evidence_map) == []

    # Tampered nested summary must be rejected by final validation.
    tampered = result.model_copy(deep=True)
    tampered.brief = tampered.brief.model_copy(
        update={
            "scope_summary": (
                "Build a personal portfolio website with an About page "
                "that includes a Projects gallery."
            )
        }
    )
    issues = validate_analysis_response(tampered, source, evidence_map)
    assert any("that includes" in issue for issue in issues)
    assert any("deterministic neutral summary" in issue for issue in issues)
