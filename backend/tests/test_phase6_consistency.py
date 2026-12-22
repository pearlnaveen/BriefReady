import json
from unittest.mock import MagicMock, patch

import pytest

from app.analyzer import (
    _build_evidence_map,
    analyze_request,
    merge_review_decisions,
    validate_analysis_response,
)
from app.config import settings
from app.evidence import extract_ambiguity_candidates, extract_evidence_spans
from app.providers import GroqProvider, ProviderFailure
from app.schemas import (
    AnalysisResponse,
    LLMDecisionReviewOutput,
    build_decision_review_schema,
)


FAKE_KEY = "gsk_test_phase6_dummy_key"


def _pass1_payload(source: str, title: str, amb_flags: list[dict] | None = None) -> dict:
    spans = extract_evidence_spans(source)
    return {
        "project_title": title,
        "objective": f"Deliver {title.lower()}.",
        "requirements": [
            {
                "status": "confirmed",
                "evidence_id": span.id,
                "category": "Functional",
                "statement": f"{span.text}.",
                "explanation": "Explicitly requested.",
                "client_question": None,
            }
            for span in spans
        ],
        "ambiguity_flags": amb_flags or [],
        "unresolved_decisions": [],
        "assumptions": [],
    }


def _mock_groq_http_ok(content: dict, fingerprint: str = "fp_test_1") -> MagicMock:
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {
        "system_fingerprint": fingerprint,
        "usage": {"prompt_tokens": 120, "completion_tokens": 60},
        "choices": [
            {
                "finish_reason": "stop",
                "message": {"content": json.dumps(content)},
            }
        ],
    }
    return resp


def test_groq_payload_includes_default_seed_and_respects_none():
    seeded = GroqProvider(api_key=FAKE_KEY, model="openai/gpt-oss-20b")
    payload_seeded = seeded._build_payload("hi", {"type": "json_object"})
    assert payload_seeded["seed"] == 42
    assert payload_seeded["reasoning_effort"] == "low"

    unseeded = GroqProvider(
        api_key=FAKE_KEY,
        model="openai/gpt-oss-20b",
        seed=None,
        reasoning_effort="medium",
    )
    payload_unseeded = unseeded._build_payload("hi", {"type": "json_object"})
    assert "seed" not in payload_unseeded
    assert payload_unseeded["reasoning_effort"] == "medium"


def test_decision_review_schema_is_strict_and_flat():
    schema = build_decision_review_schema()
    assert schema["additionalProperties"] is False
    assert schema["required"] == ["unresolved_decisions"]
    item = schema["properties"]["unresolved_decisions"]["items"]
    assert item["additionalProperties"] is False
    assert set(item["required"]) == {
        "decision",
        "why_it_matters",
        "suggested_question",
        "priority",
    }
    assert item["properties"]["priority"]["enum"] == ["high", "medium", "low"]


@pytest.mark.parametrize(
    ("title", "source", "review_decisions"),
    [
        (
            "Healthcare Appointment Booking",
            "Build a healthcare appointment booking system where patients book doctor visits and clinics manage schedules.",
            [
                {
                    "decision": "User roles and permissions",
                    "why_it_matters": "Controls patient, doctor, and staff access.",
                    "suggested_question": "Which user roles need separate logins and permissions?",
                    "priority": "high",
                },
                {
                    "decision": "Cancellation and rescheduling rules",
                    "why_it_matters": "Defines core scheduling workflow.",
                    "suggested_question": "What cancellation or rescheduling rules should apply?",
                    "priority": "medium",
                },
            ],
        ),
        (
            "Personal Portfolio",
            "Build a personal portfolio website with an About page and a Projects gallery.",
            [
                {
                    "decision": "Content ownership",
                    "why_it_matters": "Determines who provides copy and project media.",
                    "suggested_question": "Will you supply the About text and project details?",
                    "priority": "high",
                }
            ],
        ),
        (
            "E-commerce Platform",
            "Build an online store where customers browse products, add items to cart, and complete checkout.",
            [
                {
                    "decision": "Payment gateway provider",
                    "why_it_matters": "Blocks checkout integration.",
                    "suggested_question": "Which payment provider should process orders?",
                    "priority": "high",
                }
            ],
        ),
        (
            "Educational Platform",
            "Create an educational platform where instructors publish courses and students track lesson progress.",
            [
                {
                    "decision": "Course access model",
                    "why_it_matters": "Determines enrollment and visibility rules.",
                    "suggested_question": "Are courses open, invite-only, or cohort-based?",
                    "priority": "high",
                }
            ],
        ),
        (
            "SaaS Application",
            "Develop a multi-tenant SaaS application where teams invite members and manage workspaces.",
            [
                {
                    "decision": "Tenant isolation and billing model",
                    "why_it_matters": "Shapes data partitioning and account lifecycle.",
                    "suggested_question": "How should teams be isolated and provisioned?",
                    "priority": "high",
                }
            ],
        ),
        (
            "Short Underspecified Request",
            "Build an internal web portal.",
            [
                {
                    "decision": "Core portal workflows",
                    "why_it_matters": "Defines primary user tasks and scope.",
                    "suggested_question": "What key tasks must users perform inside the portal?",
                    "priority": "high",
                }
            ],
        ),
    ],
)
def test_second_pass_works_domain_agnostically_for_groq_and_ollama(
    title: str, source: str, review_decisions: list[dict]
):
    pass1 = _pass1_payload(source, title)
    pass2 = {"unresolved_decisions": review_decisions}

    # Test Groq path
    with patch.object(settings, "llm_provider", "groq"), patch.object(
        settings, "groq_api_key", FAKE_KEY
    ), patch.object(
        GroqProvider, "generate_classification", return_value=pass1
    ), patch.object(
        GroqProvider, "generate_decision_review", return_value=pass2
    ) as mock_groq_review:
        groq_result = analyze_request(source)

    # Test Ollama path (same contract, identical post-processing)
    with patch.object(settings, "llm_provider", "ollama"), patch(
        "app.analyzer.call_ollama", return_value=pass1
    ), patch(
        "app.analyzer.call_ollama_decision_review", return_value=pass2
    ) as mock_ollama_review:
        ollama_result = analyze_request(source)

    assert mock_groq_review.call_count == 1
    assert mock_ollama_review.call_count == 1
    assert groq_result.model_dump() == ollama_result.model_dump()

    # Evidence & confirmed scope untouched; decisions added separately
    spans = extract_evidence_spans(source)
    ambs = extract_ambiguity_candidates(source)
    assert (
        validate_analysis_response(
            groq_result, source, _build_evidence_map(spans, ambs)
        )
        == []
    )
    assert len(groq_result.unresolved_decisions) == len(review_decisions)
    assert len(groq_result.deliverables_checklist) == len(spans)
    assert len(groq_result.brief.confirmed_scope) == len(spans)
    AnalysisResponse.model_validate(groq_result.model_dump())


def test_explicit_request_with_no_unresolved_decisions_stays_empty():
    source = (
        "Build a static single-page HTML event announcement for TechDay 2027 "
        "displaying date, venue address, speaker list, and registration link."
    )
    pass1 = _pass1_payload(source, "TechDay 2027 Page")
    pass2 = {"unresolved_decisions": []}

    with patch.object(settings, "llm_provider", "groq"), patch.object(
        settings, "groq_api_key", FAKE_KEY
    ), patch.object(
        GroqProvider, "generate_classification", return_value=pass1
    ), patch.object(
        GroqProvider, "generate_decision_review", return_value=pass2
    ) as mock_review:
        result = analyze_request(source)

    assert mock_review.call_count == 1
    assert result.unresolved_decisions == []
    assert result.client_questions == []


def test_second_pass_skipped_when_primary_pass_already_has_decisions():
    source = "Build a website where users can upload documents."
    pass1 = _pass1_payload(source, "Doc Site")
    pass1["unresolved_decisions"] = [
        {
            "decision": "Maximum file size",
            "why_it_matters": "Controls storage usage.",
            "suggested_question": "What max upload size should apply?",
            "priority": "high",
        }
    ]

    with patch.object(settings, "llm_provider", "groq"), patch.object(
        settings, "groq_api_key", FAKE_KEY
    ), patch.object(
        GroqProvider, "generate_classification", return_value=pass1
    ), patch.object(
        GroqProvider, "generate_decision_review"
    ) as mock_review:
        result = analyze_request(source)

    mock_review.assert_not_called()
    assert len(result.unresolved_decisions) == 1


def test_second_pass_failure_preserves_verified_pass1_output():
    source = "Build a clinic scheduling app for doctors and staff."
    pass1 = _pass1_payload(source, "Clinic App")

    with patch.object(settings, "llm_provider", "groq"), patch.object(
        settings, "groq_api_key", FAKE_KEY
    ), patch.object(
        GroqProvider, "generate_classification", return_value=pass1
    ), patch.object(
        GroqProvider,
        "generate_decision_review",
        side_effect=ProviderFailure("rate limit"),
    ):
        result = analyze_request(source)

    assert len(result.requirements) >= 1
    assert result.unresolved_decisions == []
    AnalysisResponse.model_validate(result.model_dump())


def test_second_pass_deduplicates_against_ambiguity_flags_and_filters_irrelevant():
    source = "Build a modern clinic dashboard for nurses."
    pass1 = _pass1_payload(
        source,
        "Clinic Dashboard",
        amb_flags=[
            {
                "evidence_id": "A1",
                "term": "modern",
                "why_unclear": "Subjective design word.",
                "clarification_needed": "Share 2-3 reference designs?",
            }
        ],
    )

    with patch.object(settings, "llm_provider", "ollama"), patch(
        "app.analyzer.call_ollama", return_value=pass1
    ):
        base = analyze_request(source)

    spans = extract_evidence_spans(source)
    ambs = extract_ambiguity_candidates(source)
    review_out = LLMDecisionReviewOutput.model_validate(
        {
            "unresolved_decisions": [
                {
                    "decision": "modern",
                    "why_it_matters": "Duplicate of ambiguity term.",
                    "suggested_question": "Share 2-3 reference designs",
                    "priority": "low",
                },
                {
                    "decision": "Payment gateway provider",
                    "why_it_matters": "Irrelevant to clinic dashboard.",
                    "suggested_question": "Which payment provider should process orders?",
                    "priority": "high",
                },
                {
                    "decision": "Access control model",
                    "why_it_matters": "Nurses access patient-facing schedules.",
                    "suggested_question": "How should nurses authenticate?",
                    "priority": "high",
                },
            ]
        }
    )

    updated, added, filtered = merge_review_decisions(
        base, review_out, source, _build_evidence_map(spans, ambs)
    )
    assert added == 1
    assert filtered == 1
    assert [d.decision for d in updated.unresolved_decisions] == ["Access control model"]
    # Priority ordering: high before medium
    assert updated.client_questions[0].priority == "high"
    assert updated.client_questions[1].priority == "medium"


def test_groq_decision_review_sends_seed_and_records_metadata():
    provider = GroqProvider(
        api_key=FAKE_KEY, model="openai/gpt-oss-20b", reasoning_effort="medium", seed=42
    )
    mock_client = MagicMock()
    mock_post = mock_client.__enter__.return_value.post
    mock_post.return_value = _mock_groq_http_ok({"unresolved_decisions": []})

    with patch("app.providers.httpx.Client", return_value=mock_client):
        data = provider.generate_decision_review(
            "Build a clinic dashboard.", ["Build a clinic dashboard."], []
        )

    assert data == {"unresolved_decisions": []}
    sent = mock_post.call_args.kwargs["json"]
    assert sent["seed"] == 42
    assert sent["reasoning_effort"] == "medium"
    assert sent["response_format"]["json_schema"]["name"] == "briefready_decision_review"
    assert provider.last_review_metadata["completion_tokens"] == 60
    assert provider.last_review_metadata["system_fingerprint"] == "fp_test_1"
