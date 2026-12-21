import json
from unittest.mock import MagicMock, patch

import pytest
from pydantic import ValidationError

from app.analyzer import (
    AnalyzerFailure,
    analyze_with_ollama,
    build_analysis_response,
    call_ollama,
)
from app.evidence import extract_ambiguity_candidates, extract_evidence_spans
from app.schemas import (
    LLMAmbiguityFlag,
    LLMClassificationOutput,
    LLMRequirement,
    build_ollama_response_schema,
)


PORTFOLIO_REQUEST = (
    "Build a modern portfolio website. "
    "Include an About page. "
    "Include a Projects gallery."
)


def test_1_confirmed_requirement_with_valid_evidence_id():
    spans = extract_evidence_spans(PORTFOLIO_REQUEST)
    ambs = extract_ambiguity_candidates(PORTFOLIO_REQUEST)

    llm_out = LLMClassificationOutput.model_validate(
        {
            "project_title": "Portfolio Website",
            "objective": "Create a portfolio website.",
            "requirements": [
                {
                    "status": "confirmed",
                    "evidence_id": "E1",
                    "category": "Functional",
                    "statement": "Build a portfolio website.",
                    "explanation": "Explicitly requested.",
                    "client_question": None,
                }
            ],
        }
    )
    result, issues, rejected = build_analysis_response(
        llm_out, PORTFOLIO_REQUEST, spans, ambs
    )
    assert issues == []
    assert rejected == 0
    assert result is not None
    assert result.requirements[0].evidence_quote == spans[0].text


def test_2_unclear_requirement_with_valid_evidence_id():
    spans = extract_evidence_spans(PORTFOLIO_REQUEST)
    ambs = extract_ambiguity_candidates(PORTFOLIO_REQUEST)

    llm_out = LLMClassificationOutput.model_validate(
        {
            "project_title": "Portfolio Website",
            "objective": "Create a modern portfolio website.",
            "requirements": [
                {
                    "status": "unclear",
                    "evidence_id": "E1",
                    "category": "Design",
                    "statement": "Portfolio should have a modern design.",
                    "explanation": "Modern is subjective.",
                    "client_question": "What visual style should the site follow?",
                }
            ],
        }
    )
    result, issues, rejected = build_analysis_response(
        llm_out, PORTFOLIO_REQUEST, spans, ambs
    )
    assert issues == []
    assert rejected == 0
    assert result is not None
    assert result.requirements[0].status == "unclear"
    assert result.requirements[0].evidence_quote == spans[0].text


def test_3_missing_requirement_with_null_evidence_id():
    spans = extract_evidence_spans(PORTFOLIO_REQUEST)
    ambs = extract_ambiguity_candidates(PORTFOLIO_REQUEST)

    llm_out = LLMClassificationOutput.model_validate(
        {
            "project_title": "Portfolio Website",
            "objective": "Create a portfolio website.",
            "requirements": [
                {
                    "status": "confirmed",
                    "evidence_id": "E1",
                    "category": "Functional",
                    "statement": "Build a portfolio website.",
                    "explanation": "Explicitly requested.",
                    "client_question": None,
                },
                {
                    "status": "missing",
                    "evidence_id": None,
                    "category": "Design",
                    "statement": "Brand colors are not specified.",
                    "explanation": "Missing from request.",
                    "client_question": "Which brand colors should be used?",
                },
            ],
        }
    )
    result, issues, rejected = build_analysis_response(
        llm_out, PORTFOLIO_REQUEST, spans, ambs
    )
    assert issues == []
    assert rejected == 0
    assert result is not None
    assert result.requirements[1].evidence_quote is None


def test_4_omitted_evidence_id_is_rejected():
    with pytest.raises(ValidationError):
        LLMRequirement.model_validate(
            {
                "status": "confirmed",
                "category": "Functional",
                "statement": "Build a portfolio website.",
                "explanation": "Explicitly requested.",
            }
        )

    with pytest.raises(ValidationError):
        LLMAmbiguityFlag.model_validate(
            {
                "term": "modern",
                "why_unclear": "Subjective.",
                "clarification_needed": "Provide examples.",
            }
        )


def test_5_explicit_null_evidence_id_for_confirmed_and_unclear_rejected():
    for status in ("confirmed", "unclear"):
        with pytest.raises(ValidationError, match="requires a non-empty"):
            LLMRequirement.model_validate(
                {
                    "status": status,
                    "evidence_id": None,
                    "category": "Functional",
                    "statement": "Build a portfolio website.",
                    "explanation": "Missing ID.",
                }
            )


def test_6_unknown_evidence_id_rejected():
    spans = extract_evidence_spans(PORTFOLIO_REQUEST)
    ambs = extract_ambiguity_candidates(PORTFOLIO_REQUEST)

    llm_out = LLMClassificationOutput.model_validate(
        {
            "project_title": "Portfolio Website",
            "objective": "Create a portfolio website.",
            "requirements": [
                {
                    "status": "confirmed",
                    "evidence_id": "E99",
                    "category": "Functional",
                    "statement": "Build a portfolio website.",
                    "explanation": "Unknown ID.",
                }
            ],
        }
    )
    result, issues, rejected = build_analysis_response(
        llm_out, PORTFOLIO_REQUEST, spans, ambs
    )
    assert result is None
    assert rejected == 1
    assert any("E99" in issue for issue in issues)


def test_7_invalid_ambiguity_evidence_id_rejected():
    spans = extract_evidence_spans(PORTFOLIO_REQUEST)
    ambs = extract_ambiguity_candidates(PORTFOLIO_REQUEST)

    for bad_flag_id in (None, "", "   "):
        with pytest.raises(ValidationError):
            LLMAmbiguityFlag.model_validate(
                {
                    "evidence_id": bad_flag_id,
                    "term": "modern",
                    "why_unclear": "Subjective.",
                    "clarification_needed": "Share references.",
                }
            )

    llm_out = LLMClassificationOutput.model_validate(
        {
            "project_title": "Portfolio Website",
            "objective": "Create a portfolio website.",
            "requirements": [
                {
                    "status": "confirmed",
                    "evidence_id": "E1",
                    "category": "Functional",
                    "statement": "Build a portfolio website.",
                    "explanation": "Explicit.",
                }
            ],
            "ambiguity_flags": [
                {
                    "evidence_id": "A99",
                    "term": "modern",
                    "why_unclear": "Subjective.",
                    "clarification_needed": "Share references.",
                }
            ],
        }
    )
    result, issues, rejected = build_analysis_response(
        llm_out, PORTFOLIO_REQUEST, spans, ambs
    )
    assert result is None
    assert rejected == 1
    assert any("A99" in issue for issue in issues)


def test_8_multiple_requirements_with_distinct_evidence_ids():
    spans = extract_evidence_spans(PORTFOLIO_REQUEST)
    ambs = extract_ambiguity_candidates(PORTFOLIO_REQUEST)

    llm_out = LLMClassificationOutput.model_validate(
        {
            "project_title": "Portfolio Website",
            "objective": "Build a portfolio with About and Projects sections.",
            "requirements": [
                {
                    "status": "confirmed",
                    "evidence_id": "E1",
                    "category": "Functional",
                    "statement": "Build a portfolio website.",
                    "explanation": "Explicitly requested.",
                },
                {
                    "status": "confirmed",
                    "evidence_id": "E2",
                    "category": "Functional",
                    "statement": "Include an About page.",
                    "explanation": "Explicitly requested.",
                },
                {
                    "status": "confirmed",
                    "evidence_id": "E3",
                    "category": "Functional",
                    "statement": "Include a Projects gallery.",
                    "explanation": "Explicitly requested.",
                },
                {
                    "status": "missing",
                    "evidence_id": None,
                    "category": "Design",
                    "statement": "Visual style references are not specified.",
                    "explanation": "Not provided.",
                    "client_question": "What visual style should we follow?",
                },
            ],
            "ambiguity_flags": [
                {
                    "evidence_id": "A1",
                    "term": "modern",
                    "why_unclear": "Subjective term.",
                    "clarification_needed": "Share 2-3 reference websites.",
                }
            ],
        }
    )
    result, issues, rejected = build_analysis_response(
        llm_out, PORTFOLIO_REQUEST, spans, ambs
    )
    assert issues == []
    assert rejected == 0
    assert result is not None
    assert [r.evidence_quote for r in result.requirements] == [
        spans[0].text,
        spans[1].text,
        spans[2].text,
        None,
    ]
    assert result.ambiguity_flags[0].evidence_quote == ambs[0].text


def test_9_retry_succeeds_after_omitted_or_invalid_evidence_id():
    omitted_id = {
        "project_title": "Portfolio Website",
        "objective": "Build a portfolio website.",
        "requirements": [
            {
                "status": "confirmed",
                "category": "Functional",
                "statement": "Build a portfolio website.",
                "explanation": "Explicitly requested.",
            }
        ],
    }
    valid_second = {
        "project_title": "Portfolio Website",
        "objective": "Build a portfolio website.",
        "requirements": [
            {
                "status": "confirmed",
                "evidence_id": "E1",
                "category": "Functional",
                "statement": "Build a portfolio website.",
                "explanation": "Explicitly requested.",
                "client_question": None,
            }
        ],
        "ambiguity_flags": [],
        "unresolved_decisions": [],
        "assumptions": [],
    }

    with patch(
        "app.analyzer.call_ollama", side_effect=[omitted_id, valid_second]
    ) as mock_call:
        result = analyze_with_ollama(PORTFOLIO_REQUEST)

    assert mock_call.call_count == 2
    assert result.requirements[0].evidence_quote == "Build a modern portfolio website"


def test_10_strict_failure_after_retry_exhaustion():
    always_null = {
        "project_title": "Portfolio Website",
        "objective": "Build a portfolio website.",
        "requirements": [
            {
                "status": "confirmed",
                "evidence_id": None,
                "category": "Functional",
                "statement": "Build a portfolio website.",
                "explanation": "Missing ID.",
                "client_question": None,
            }
        ],
        "ambiguity_flags": [],
        "unresolved_decisions": [],
        "assumptions": [],
    }

    with patch(
        "app.analyzer.call_ollama", side_effect=[always_null, always_null]
    ) as mock_call:
        with pytest.raises(AnalyzerFailure, match="schema validation"):
            analyze_with_ollama(PORTFOLIO_REQUEST)

    assert mock_call.call_count == 2


def test_dynamic_ollama_schema_requires_and_constrains_evidence_ids():
    schema = build_ollama_response_schema(["E1", "E2", "E3"], ["A1"])

    req_item = schema["properties"]["requirements"]["items"]
    assert "evidence_id" in req_item["required"]
    assert "status" in req_item["required"]
    assert list(req_item["properties"].keys()).index("status") < list(
        req_item["properties"].keys()
    ).index("evidence_id")
    assert req_item["properties"]["evidence_id"] == {
        "anyOf": [
            {"type": "string", "enum": ["E1", "E2", "E3"]},
            {"type": "null"},
        ]
    }
    assert req_item["additionalProperties"] is False

    flag_item = schema["properties"]["ambiguity_flags"]["items"]
    assert "evidence_id" in flag_item["required"]
    assert flag_item["properties"]["evidence_id"] == {
        "type": "string",
        "enum": ["A1", "E1", "E2", "E3"],
    }
    assert flag_item["additionalProperties"] is False

    # Verify call_ollama sends the constrained schema to Ollama
    spans = extract_evidence_spans(PORTFOLIO_REQUEST)
    ambs = extract_ambiguity_candidates(PORTFOLIO_REQUEST)
    mock_resp = MagicMock()
    mock_resp.raise_for_status.return_value = None
    mock_resp.json.return_value = {
        "message": {
            "content": json.dumps(
                {
                    "project_title": "Portfolio",
                    "objective": "Portfolio",
                    "requirements": [
                        {
                            "status": "confirmed",
                            "evidence_id": "E1",
                            "category": "Functional",
                            "statement": "Build a portfolio website.",
                            "explanation": "Explicit.",
                            "client_question": None,
                        }
                    ],
                    "ambiguity_flags": [],
                    "unresolved_decisions": [],
                    "assumptions": [],
                }
            )
        }
    }
    mock_client = MagicMock()
    mock_post = mock_client.__enter__.return_value.post
    mock_post.return_value = mock_resp

    with patch("app.analyzer.httpx.Client", return_value=mock_client):
        call_ollama(PORTFOLIO_REQUEST, spans, ambs)

    sent_format = mock_post.call_args.kwargs["json"]["format"]
    assert sent_format["properties"]["requirements"]["items"]["properties"][
        "evidence_id"
    ]["anyOf"][0]["enum"] == ["E1", "E2", "E3"]
    assert sent_format["properties"]["ambiguity_flags"]["items"]["properties"][
        "evidence_id"
    ]["enum"] == ["A1", "E1", "E2", "E3"]
