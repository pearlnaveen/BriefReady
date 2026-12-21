import pytest

from app.evidence import (
    EvidenceSpan,
    extract_ambiguity_candidates,
    extract_evidence_spans,
    find_exact_quote,
    verify_evidence_span,
)


def test_single_sentence():
    source = "Build a portfolio website for a photographer."
    spans = extract_evidence_spans(source)
    assert len(spans) == 1
    assert spans[0].id == "E1"
    assert spans[0].text == "Build a portfolio website for a photographer"
    assert verify_evidence_span(source, spans[0])


def test_multiple_sentences():
    source = (
        "Build a portfolio website. "
        "Include an About page. "
        "Add a contact form!"
    )
    spans = extract_evidence_spans(source)
    assert [s.id for s in spans] == ["E1", "E2", "E3"]
    assert [s.text for s in spans] == [
        "Build a portfolio website",
        "Include an About page",
        "Add a contact form",
    ]
    for span in spans:
        assert verify_evidence_span(source, span)


def test_bullet_list_extraction():
    source = (
        "Required features:\n"
        "- Users can upload PDF files\n"
        "* Users can search uploaded files\n"
        "• Admins can delete outdated files"
    )
    spans = extract_evidence_spans(source)
    assert [s.text for s in spans] == [
        "Users can upload PDF files",
        "Users can search uploaded files",
        "Admins can delete outdated files",
    ]
    for span in spans:
        assert verify_evidence_span(source, span)


def test_numbered_list_extraction():
    source = (
        "1. Students can mark attendance.\n"
        "2) Teachers can export monthly reports.\n"
        "3. Admins manage class schedules."
    )
    spans = extract_evidence_spans(source)
    assert [s.text for s in spans] == [
        "Students can mark attendance",
        "Teachers can export monthly reports",
        "Admins manage class schedules",
    ]
    for span in spans:
        assert verify_evidence_span(source, span)


def test_compound_sentence_splits_meaningful_clauses():
    source = (
        "Build a website where users can upload project documents "
        "and search their contents."
    )
    spans = extract_evidence_spans(source)
    assert len(spans) == 2
    assert spans[0].text == "Build a website where users can upload project documents"
    assert spans[1].text == "search their contents"
    for span in spans:
        assert verify_evidence_span(source, span)


def test_short_compound_sentence_is_not_over_fragmented():
    source = "Add login and logout."
    spans = extract_evidence_spans(source)
    assert len(spans) == 1
    assert spans[0].text == "Add login and logout"
    assert verify_evidence_span(source, spans[0])


def test_newlines_and_blank_lines():
    source = "\n  Build a booking app.\n\n\r\n  Send email reminders.  \n"
    spans = extract_evidence_spans(source)
    assert [s.text for s in spans] == [
        "Build a booking app",
        "Send email reminders",
    ]
    for span in spans:
        assert verify_evidence_span(source, span)


def test_empty_and_whitespace_input():
    assert extract_evidence_spans("") == []
    assert extract_evidence_spans("   \n\t  ") == []
    assert extract_ambiguity_candidates("") == []


def test_duplicate_content_same_context_is_deduplicated():
    source = "Build a dashboard. Build a dashboard. Add export to CSV."
    spans = extract_evidence_spans(source)
    assert [s.text for s in spans] == [
        "Build a dashboard",
        "Add export to CSV",
    ]


def test_duplicate_instruction_in_different_section_context_is_preserved():
    source = (
        "Admin portal:\n"
        "- Export monthly reports\n"
        "Teacher portal:\n"
        "- Export monthly reports"
    )
    spans = extract_evidence_spans(source)
    assert len(spans) == 2
    assert spans[0].text == "Export monthly reports"
    assert spans[1].text == "Export monthly reports"
    assert spans[0].start != spans[1].start
    for span in spans:
        assert verify_evidence_span(source, span)


def test_internal_punctuation_is_preserved():
    source = "Support user-friendly sign-up (OAuth/email) for B2B & B2C teams."
    spans = extract_evidence_spans(source)
    assert len(spans) == 1
    assert spans[0].text == "Support user-friendly sign-up (OAuth/email) for B2B & B2C teams"
    assert verify_evidence_span(source, spans[0])


def test_invalid_evidence_positions_rejected():
    source = "Build a website for students."
    assert verify_evidence_span(source, EvidenceSpan("E1", "Build", -1, 4)) is False
    assert verify_evidence_span(source, EvidenceSpan("E1", "Build", 0, 100)) is False
    assert verify_evidence_span(source, EvidenceSpan("E1", "Build", 5, 5)) is False
    assert verify_evidence_span(source, EvidenceSpan("E1", "Wrong", 0, 5)) is False


@pytest.mark.parametrize(
    "term",
    [
        "modern",
        "simple",
        "user-friendly",
        "fast",
        "quickly",
        "secure",
        "scalable",
        "robust",
        "seamless",
        "intuitive",
        "efficient",
        "attractive",
        "lightweight",
        "flexible",
        "real-time",
    ],
)
def test_ambiguity_candidates_detect_all_required_terms(term: str):
    source = f"Build a {term} web application for our team."
    candidates = extract_ambiguity_candidates(source)
    assert len(candidates) >= 1
    assert any(c.text.lower() == term.lower() for c in candidates)
    for c in candidates:
        assert c.id.startswith("A")
        assert verify_evidence_span(source, c)


def test_ambiguity_candidates_deduplicate_repeated_terms():
    source = "Build a modern app with a Modern dashboard and modern icons."
    candidates = extract_ambiguity_candidates(source)
    assert len(candidates) == 1
    assert candidates[0].id == "A1"
    assert candidates[0].text == "modern"
    assert verify_evidence_span(source, candidates[0])


def test_find_exact_quote_behaviour():
    source = "Build a website where Users can upload files."
    assert find_exact_quote("users can upload files", source) == "Users can upload files"
    assert find_exact_quote("delete users", source) is None
    assert find_exact_quote("   ", source) is None
