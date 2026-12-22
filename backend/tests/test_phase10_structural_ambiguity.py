from unittest.mock import patch

from app.analyzer import (
    _build_evidence_map,
    analyze_request,
    merge_review_decisions,
    validate_analysis_response,
)
from app.config import settings
from app.evidence import extract_ambiguity_candidates, extract_evidence_spans
from app.prompts import (
    DECISION_REVIEW_SYSTEM_INSTRUCTIONS,
    PROMPT_VERSION,
    SYSTEM_INSTRUCTIONS,
    build_decision_review_prompt,
)
from app.providers import GroqProvider, ProviderFailure
from app.schemas import AnalysisResponse, LLMDecisionReviewOutput


FAKE_KEY = "gsk_test_phase10_3_dummy_key"


def _pass1_single_span(source: str, title: str, decisions: list[dict] | None = None) -> dict:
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
        "ambiguity_flags": [],
        "unresolved_decisions": decisions or [],
        "assumptions": [],
    }


def test_prompts_cover_all_structural_ambiguity_dimensions_domain_agnostically():
    assert PROMPT_VERSION == "phase10.5-v1"
    for prompt in (SYSTEM_INSTRUCTIONS, DECISION_REVIEW_SYSTEM_INSTRUCTIONS):
        lower = prompt.lower()
        assert "information architecture" in lower
        assert "single-page" in lower and "multi-page" in lower
        assert "separate" in lower and ("nested" in lower or "nesting" in lower)
        assert "module" in lower
        assert "roles or permissions" in lower
        assert "explicit" in lower

    review_prompt = build_decision_review_prompt(
        "Build a platform with modules A and B.",
        ["Build a platform with modules A and B."],
        [],
    )
    assert "structural/organizational" in review_prompt.lower()
    assert "highest priority first" in review_prompt.lower()


def test_portfolio_structural_ambiguity_kept_separate_from_confirmed_scope():
    source = (
        "Build a personal portfolio website with an About page and a Projects gallery."
    )
    pass1 = {
        "project_title": "Personal Portfolio Website",
        "objective": "Present personal background and selected projects online.",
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
    pass2 = {
        "unresolved_decisions": [
            {
                "decision": "Page and section structure",
                "why_it_matters": "Determines navigation, routing, and layout architecture.",
                "suggested_question": (
                    "Should the About page and Projects gallery be separate pages, "
                    "or sections within a single page?"
                ),
                "priority": "high",
            }
        ]
    }

    with patch.object(settings, "llm_provider", "groq"), patch.object(
        settings, "groq_api_key", FAKE_KEY
    ), patch.object(
        GroqProvider, "generate_classification", return_value=pass1
    ), patch.object(
        GroqProvider, "generate_decision_review", return_value=pass2
    ):
        result = analyze_request(source)

    assert len(result.brief.confirmed_scope) == 2
    assert "that includes" not in result.brief.scope_summary.lower()
    assert len(result.unresolved_decisions) == 1
    assert "separate pages" in result.unresolved_decisions[0].suggested_question.lower()
    assert result.unresolved_decisions[0].priority == "high"
    # Ambiguity must never leak into confirmed_scope or deliverables_checklist.
    assert len(result.deliverables_checklist) == 2
    assert all(
        "separate pages" not in item.lower() for item in result.brief.confirmed_scope
    )
    AnalysisResponse.model_validate(result.model_dump())


def test_saas_module_organization_structural_decision():
    source = "Build a SaaS platform with billing, analytics, and user management modules."
    pass1 = _pass1_single_span(source, "SaaS Platform")
    pass2 = {
        "unresolved_decisions": [
            {
                "decision": "Module organization and access flow",
                "why_it_matters": "Shapes navigation, workspace boundaries, and module dependencies.",
                "suggested_question": (
                    "Should billing, analytics, and user management be independent modules "
                    "with separate access, or tabs within a unified dashboard?"
                ),
                "priority": "high",
            }
        ]
    }

    with patch("app.analyzer.call_ollama", return_value=pass1), patch(
        "app.analyzer.call_ollama_decision_review", return_value=pass2
    ):
        result = analyze_request(source)

    assert len(result.requirements) == 1
    assert len(result.unresolved_decisions) == 1
    assert "independent modules" in result.unresolved_decisions[0].suggested_question.lower()
    assert "module organization" in result.unresolved_decisions[0].decision.lower()


def test_clinic_portal_dashboard_organization_decision():
    source = "Develop a clinic portal with patient and doctor dashboards."
    pass1 = _pass1_single_span(source, "Clinic Portal")
    pass2 = {
        "unresolved_decisions": [
            {
                "decision": "Role-specific dashboard boundaries",
                "why_it_matters": "Defines routing, authentication, and data visibility rules.",
                "suggested_question": (
                    "Should the patient and doctor dashboards be separate role-specific "
                    "interfaces with distinct navigation and access permissions?"
                ),
                "priority": "high",
            }
        ]
    }

    with patch("app.analyzer.call_ollama", return_value=pass1), patch(
        "app.analyzer.call_ollama_decision_review", return_value=pass2
    ):
        result = analyze_request(source)

    assert len(result.unresolved_decisions) == 1
    assert result.unresolved_decisions[0].priority == "high"
    assert "role-specific" in result.unresolved_decisions[0].suggested_question.lower()


def test_ecommerce_functional_organization_decision():
    source = (
        "Create an e-commerce application with product catalog, shopping cart, "
        "and order management."
    )
    pass1 = _pass1_single_span(source, "E-Commerce App")
    pass2 = {
        "unresolved_decisions": [
            {
                "decision": "End-to-end functional area flow",
                "why_it_matters": "Determines how catalog, cart, and order views share state and transitions.",
                "suggested_question": (
                    "How should the product catalog, shopping cart, and order management "
                    "areas connect in the user journey?"
                ),
                "priority": "high",
            }
        ]
    }

    with patch("app.analyzer.call_ollama", return_value=pass1), patch(
        "app.analyzer.call_ollama_decision_review", return_value=pass2
    ):
        result = analyze_request(source)

    assert len(result.unresolved_decisions) == 1
    assert "order management" in result.unresolved_decisions[0].suggested_question.lower()


def test_explicit_separate_pages_and_single_page_stay_free_of_redundant_structure_questions():
    cases = [
        (
            "Build a website with separate About and Projects pages, connected through a navigation menu.",
            "Explicit Multi-Page Website",
        ),
        (
            "Build a single-page portfolio with About and Projects sections.",
            "Explicit Single-Page Portfolio",
        ),
    ]
    for source, title in cases:
        pass1 = _pass1_single_span(source, title)
        pass2 = {"unresolved_decisions": []}
        with patch("app.analyzer.call_ollama", return_value=pass1), patch(
            "app.analyzer.call_ollama_decision_review", return_value=pass2
        ):
            result = analyze_request(source)
        assert result.unresolved_decisions == []
        assert result.client_questions == []


def test_priority_ordering_preserves_high_priority_structural_decision_within_cap():
    source = "Build a SaaS platform with billing, analytics, and user management modules."
    pass1 = _pass1_single_span(source, "SaaS Platform")

    with patch("app.analyzer.call_ollama", return_value=pass1):
        base = analyze_request(source)

    spans = extract_evidence_spans(source)
    ambs = extract_ambiguity_candidates(source)
    # Place 5 low/medium items BEFORE a high-priority structural decision.
    review_out = LLMDecisionReviewOutput.model_validate(
        {
            "unresolved_decisions": [
                {
                    "decision": f"Minor preference {i}",
                    "why_it_matters": "Nice to clarify.",
                    "suggested_question": f"What minor preference {i} do you prefer?",
                    "priority": "low" if i % 2 == 0 else "medium",
                }
                for i in range(1, 6)
            ]
            + [
                {
                    "decision": "Module organization and layout",
                    "why_it_matters": "Blocks architecture and navigation design.",
                    "suggested_question": "Should modules be separate views or tabs in one dashboard?",
                    "priority": "high",
                }
            ]
        }
    )

    updated, added, filtered = merge_review_decisions(
        base, review_out, source, _build_evidence_map(spans, ambs), max_added=5
    )
    assert added == 5
    assert filtered == 0
    assert updated.unresolved_decisions[0].decision == "Module organization and layout"
    assert updated.unresolved_decisions[0].priority == "high"
    # Verify high-priority item beat lower-priority earlier entries and cap stayed at 5.
    assert len(updated.unresolved_decisions) == 5
    assert updated.client_questions[0].priority == "high"
    assert validate_analysis_response(updated, source, _build_evidence_map(spans, ambs)) == []


def test_duplicate_structural_decision_prevented_and_high_priority_wins():
    source = "Build a clinic portal with patient and doctor dashboards."
    pass1 = _pass1_single_span(
        source,
        "Clinic Portal",
        decisions=[
            {
                "decision": "Dashboard layout.",
                "why_it_matters": "Lower priority copy.",
                "suggested_question": "Should dashboards be separate views?",
                "priority": "low",
            },
            {
                "decision": "Dashboard layout",
                "why_it_matters": "Blocks routing and access control.",
                "suggested_question": "Should dashboards be separate views",
                "priority": "high",
            },
        ],
    )

    with patch("app.analyzer.call_ollama", return_value=pass1):
        result = analyze_request(source)

    assert len(result.unresolved_decisions) == 1
    assert result.unresolved_decisions[0].priority == "high"


def test_pass2_failure_preserves_verified_pass1_for_both_providers():
    source = "Build a personal portfolio website with an About page and a Projects gallery."
    pass1 = _pass1_single_span(source, "Personal Portfolio")

    with patch.object(settings, "llm_provider", "groq"), patch.object(
        settings, "groq_api_key", FAKE_KEY
    ), patch.object(
        GroqProvider, "generate_classification", return_value=pass1
    ), patch.object(
        GroqProvider,
        "generate_decision_review",
        side_effect=ProviderFailure("Groq timeout"),
    ):
        groq_result = analyze_request(source)

    with patch.object(settings, "llm_provider", "ollama"), patch(
        "app.analyzer.call_ollama", return_value=pass1
    ), patch(
        "app.analyzer.call_ollama_decision_review",
        side_effect=ProviderFailure("Ollama timeout"),
    ):
        ollama_result = analyze_request(source)

    assert groq_result.model_dump() == ollama_result.model_dump()
    assert len(groq_result.requirements) == 1
    assert groq_result.unresolved_decisions == []
    AnalysisResponse.model_validate(groq_result.model_dump())
