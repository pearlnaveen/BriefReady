
from app.evidence_extractor import (
    extract_evidence_units,
    verify_evidence_unit
)


def test_extract_multiple_sentences():
    source = (
        "Build a portfolio website. "
        "Include an About page. "
        "Include a Projects page."
    )

    units = extract_evidence_units(source)

    assert len(units) == 3
    assert units[0]["text"] == "Build a portfolio website."
    assert units[1]["text"] == "Include an About page."
    assert units[2]["text"] == "Include a Projects page."


def test_evidence_positions_are_exact():
    source = "Build a website. Add a contact page."

    units = extract_evidence_units(source)

    for unit in units:
        assert verify_evidence_unit(source, unit)


def test_empty_input():
    assert extract_evidence_units("") == []
    assert extract_evidence_units("   ") == []


def test_invalid_evidence_position():
    source = "Build a website."

    unit = {
        "id": "EV-001",
        "text": "Fake requirement",
        "start": 0,
        "end": 16
    }

    assert verify_evidence_unit(source, unit) is False


def test_preserves_original_wording():
    source = "Build a simple website for students."

    units = extract_evidence_units(source)

    assert units[0]["text"] == source
    assert units[0]["start"] == 0
    assert units[0]["end"] == len(source)
