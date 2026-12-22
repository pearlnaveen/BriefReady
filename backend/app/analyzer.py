import hashlib
import json
import logging
import re
from typing import Any

import httpx
from pydantic import ValidationError

from .config import settings
from .evidence import (
    EvidenceSpan,
    extract_ambiguity_candidates,
    extract_evidence_spans,
    verify_evidence_span,
)
from .prompts import (
    DECISION_REVIEW_SYSTEM_INSTRUCTIONS,
    PROMPT_VERSION,
    SYSTEM_INSTRUCTIONS,
    build_classification_prompt,
    build_decision_review_prompt,
)
from .providers import (
    DEADLINE_EXCEEDED_MESSAGE,
    LLMProvider,
    MIN_CALL_BUDGET_SECONDS,
    ProviderFailure,
    ProviderNotConfigured,
    analysis_deadline,
    create_provider,
    effective_call_timeout,
    get_remaining_deadline_seconds,
)
from .schemas import (
    ALLOWED_CATEGORIES,
    SCHEMA_VERSION,
    AcceptanceCriterion,
    AmbiguityFlag,
    AnalysisResponse,
    BriefDraft,
    ChecklistItem,
    ClientQuestion,
    LLMClassificationOutput,
    LLMDecisionReviewOutput,
    Priority,
    Requirement,
    UnresolvedDecision,
    build_decision_review_schema,
    build_ollama_response_schema,
)


logger = logging.getLogger("briefready.analyzer")

_PRIORITY_ORDER: dict[str, int] = {"high": 0, "medium": 1, "low": 2}
_CATEGORY_MAP: dict[str, str] = {cat.lower(): cat for cat in ALLOWED_CATEGORIES}
_DEFAULT_ANALYSIS_NOTE = (
    "AI-generated draft. Review and confirm all details with the client."
)


class AnalyzerNotConfigured(Exception):
    pass


class AnalyzerFailure(Exception):
    pass


def quote_problems(data: dict[str, Any], source: str) -> list[str]:
    """
    Verify that every evidence quote is an exact substring
    of the original user request.

    Confirmed and unclear requirements require evidence.
    Missing requirements must not contain fabricated evidence.
    """
    issues: list[str] = []

    requirements = data.get("requirements", [])
    ambiguity_flags = data.get("ambiguity_flags", [])

    if not isinstance(requirements, list):
        return ["requirements must be a list"]

    if not isinstance(ambiguity_flags, list):
        return ["ambiguity_flags must be a list"]

    for item in requirements:
        if not isinstance(item, dict):
            issues.append("Every requirement must be a JSON object.")
            continue

        requirement_id = item.get("id", "unknown")
        quote = item.get("evidence_quote")
        status = item.get("status")

        if status in ("confirmed", "unclear"):
            if not isinstance(quote, str) or not quote.strip():
                issues.append(
                    f"Requirement {requirement_id} needs an evidence quote."
                )
            elif quote not in source:
                issues.append(
                    f"Requirement {requirement_id} contains a quote "
                    "that is not an exact substring of the original request."
                )
        elif status == "missing" and quote is not None:
            issues.append(
                f"Missing requirement {requirement_id} "
                "must have null evidence_quote."
            )

    for flag in ambiguity_flags:
        if not isinstance(flag, dict):
            issues.append("Every ambiguity flag must be a JSON object.")
            continue

        term = flag.get("term", "unknown")
        quote = flag.get("evidence_quote")

        if not isinstance(quote, str) or not quote.strip():
            issues.append(
                f"Ambiguity flag '{term}' needs an evidence quote."
            )
        elif quote not in source:
            issues.append(
                f"Ambiguity flag '{term}' contains a quote "
                "that is not an exact substring of the original request."
            )

    return issues


def _build_evidence_map(
    evidence_spans: list[EvidenceSpan],
    ambiguity_candidates: list[EvidenceSpan],
) -> dict[str, EvidenceSpan]:
    mapping: dict[str, EvidenceSpan] = {}
    for span in evidence_spans:
        mapping[span.id.upper()] = span
    for span in ambiguity_candidates:
        mapping[span.id.upper()] = span
    return mapping


def _resolve_evidence_quote(
    raw_id: str | None,
    evidence_map: dict[str, EvidenceSpan],
    source: str,
) -> str | None:
    """Resolve ONLY registered Python-generated evidence IDs with verified offsets."""
    if not isinstance(raw_id, str) or not raw_id.strip():
        return None

    span = evidence_map.get(raw_id.strip().upper())
    if span is None:
        return None

    if not verify_evidence_span(source, span):
        return None

    return span.text


def _normalize_category(raw_category: str) -> str:
    cleaned = raw_category.strip()
    if not cleaned:
        return "Functional"
    return _CATEGORY_MAP.get(cleaned.lower(), cleaned)


def _normalize_key(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip()).lower()


def _dedupe_preserve_order(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        cleaned = item.strip()
        if not cleaned:
            continue
        key = _normalize_key(cleaned)
        if key in seen:
            continue
        seen.add(key)
        result.append(cleaned)
    return result


# High-precision guards against generic small-model hallucinations for capabilities
# never mentioned or implied by the client request.
_CAPABILITY_RELEVANCE_RULES: tuple[tuple[re.Pattern[str], re.Pattern[str]], ...] = (
    (
        re.compile(
            r"\b(?:file\s+(?:upload|size|format|type|limit)s?|upload\s+(?:size|limit|format|type)s?|max(?:imum)?\s+(?:upload|file)\s+size)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(?:upload\w*|file\w*|document\w*|resume\w*|pdf\w*|attach\w*|import\w*)\b",
            re.IGNORECASE,
        ),
    ),
    (
        re.compile(
            r"\b(?:payment\s+(?:gateway|provider|method|processor|integration)|checkout\s+(?:flow|provider)|billing\s+(?:cycle|provider)|subscription\s+tier)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(?:pay\w*|payment\w*|checkout|order\w*|purchase\w*|cart|store\w*|shop\w*|e-?commerce|billing|subscription\w*|invoice\w*|stripe|razorpay|pric\w*)\b",
            re.IGNORECASE,
        ),
    ),
)


def _is_irrelevant_for_request(text: str, source: str) -> bool:
    """Return True when text references a capability-specific decision absent from source."""
    for decision_pattern, required_source_pattern in _CAPABILITY_RELEVANCE_RULES:
        if decision_pattern.search(text) and not required_source_pattern.search(source):
            return True
    return False


_SENTENCE_END_CHARS = ".!?"

_INCLUDE_VERB_RE = re.compile(
    r"^(?:include|includes|including|provide|provides|support|supports|offer|offers|contain|contains|have|has|add)\s+",
    re.IGNORECASE,
)


def _strip_end_punct(text: str) -> str:
    return text.strip().rstrip(_SENTENCE_END_CHARS).strip()


def _ensure_sentence(text: str) -> str:
    cleaned = text.strip()
    if not cleaned:
        return ""
    if cleaned[-1] not in _SENTENCE_END_CHARS:
        cleaned += "."
    return cleaned


def _join_natural_list(items: list[str]) -> str:
    cleaned = [item.strip() for item in items if item.strip()]
    if not cleaned:
        return ""
    if len(cleaned) == 1:
        return cleaned[0]
    if len(cleaned) == 2:
        return f"{cleaned[0]} and {cleaned[1]}"
    return f"{', '.join(cleaned[:-1])}, and {cleaned[-1]}"


def _lowercase_first_if_safe(text: str) -> str:
    """Lowercase the leading word only when it does not look like an acronym."""
    if len(text) < 2:
        return text.lower()
    if text[0].isupper() and text[1].isupper():
        return text
    return text[0].lower() + text[1:]


def format_scope_summary(confirmed_scope: list[str]) -> str:
    """
    Build a neutral, properly punctuated scope summary from deduplicated
    confirmed requirement statements without attaching trailing items as nested
    clauses onto the lead sentence (e.g., never emitting synthetic
    "<lead> that includes <item>" relationships).
    """
    items: list[str] = []
    seen_keys: set[str] = set()
    for raw_item in confirmed_scope:
        cleaned = raw_item.strip()
        if not cleaned:
            continue
        key = _normalize_key(_strip_end_punct(cleaned))
        if key in seen_keys:
            continue
        seen_keys.add(key)
        items.append(cleaned)

    if not items:
        return "No confirmed scope items were identified yet. Clarify open questions before building."

    if len(items) == 1:
        return _ensure_sentence(items[0])

    lead = _strip_end_punct(items[0])
    rest = [_strip_end_punct(item) for item in items[1:]]

    # Keep trailing "Include X" items as independent peer scope items rather than
    # attaching them as relative clauses ("that includes ...") to the previous noun phrase.
    included_clauses: list[str] = []
    other_sentences: list[str] = []
    for clause in rest:
        match = _INCLUDE_VERB_RE.match(clause)
        if match:
            remainder = clause[match.end():].strip()
            if remainder:
                included_clauses.append(_lowercase_first_if_safe(remainder))
                continue
        other_sentences.append(_ensure_sentence(clause))

    parts: list[str] = [_ensure_sentence(lead)]
    if included_clauses:
        parts.append(
            f"Additional confirmed scope includes {_join_natural_list(included_clauses)}."
        )

    parts.extend(other_sentences)
    return " ".join(parts)


def _question_dedupe_key(text: str) -> str:
    return _normalize_key(text.rstrip("?.! "))


def merge_review_decisions(
    base_response: AnalysisResponse,
    review_output: LLMDecisionReviewOutput,
    source: str,
    evidence_map: dict[str, EvidenceSpan],
    max_added: int = 5,
) -> tuple[AnalysisResponse, int, int]:
    """
    Validate, deduplicate, prioritize, and merge domain-agnostic second-pass
    unresolved decisions onto an already-verified AnalysisResponse.

    Candidates are filtered and deduplicated BEFORE sorting stably by priority
    (high -> medium -> low) and applying `max_added`, so high-impact structural
    or architectural decisions are never silently dropped behind lower-priority
    items occupying earlier slots in the raw model output.

    Never alters confirmed/unclear requirements, evidence quotes, ambiguity flags,
    or the deliverables checklist.

    Returns: (updated_response, added_count, filtered_irrelevant_count)
    """
    existing_decision_keys = {
        _question_dedupe_key(d.decision) for d in base_response.unresolved_decisions
    }
    existing_question_keys = {
        _question_dedupe_key(q.question) for q in base_response.client_questions
    }
    existing_flag_keys = {
        _question_dedupe_key(f.term) for f in base_response.ambiguity_flags
    }
    existing_flag_q_keys = {
        _question_dedupe_key(f.clarification_needed)
        for f in base_response.ambiguity_flags
    }

    ordered_raw = sorted(
        enumerate(review_output.unresolved_decisions),
        key=lambda pair: (_PRIORITY_ORDER.get(pair[1].priority, 1), pair[0]),
    )
    added_decisions: list[UnresolvedDecision] = []
    filtered_irrelevant = 0

    for _original_idx, raw_dec in ordered_raw:
        decision = raw_dec.decision.strip()
        suggested_q = raw_dec.suggested_question.strip()
        if not decision or not suggested_q:
            continue

        if _is_irrelevant_for_request(f"{decision} {suggested_q}", source):
            filtered_irrelevant += 1
            logger.debug(
                "Filtered irrelevant second-pass decision: %s", decision
            )
            continue

        dec_key = _question_dedupe_key(decision)
        q_key = _question_dedupe_key(suggested_q)
        if (
            dec_key in existing_decision_keys
            or dec_key in existing_flag_keys
            or q_key in existing_question_keys
            or q_key in existing_flag_q_keys
        ):
            continue

        if len(added_decisions) >= max_added:
            continue

        existing_decision_keys.add(dec_key)
        existing_question_keys.add(q_key)
        added_decisions.append(
            UnresolvedDecision(
                decision=decision,
                why_it_matters=raw_dec.why_it_matters.strip()
                or "Materially affects scope, implementation, or delivery.",
                suggested_question=suggested_q,
                priority=raw_dec.priority,
            )
        )

    if not added_decisions:
        return base_response, 0, filtered_irrelevant

    all_decisions = sorted(
        [*base_response.unresolved_decisions, *added_decisions],
        key=lambda d: _PRIORITY_ORDER.get(d.priority, 1),
    )
    updated_unresolved_fields = _dedupe_preserve_order(
        [
            *base_response.brief.unresolved_fields,
            *(d.decision for d in added_decisions),
        ]
    )
    updated_brief = base_response.brief.model_copy(
        update={"unresolved_fields": updated_unresolved_fields}
    )
    updated_questions = build_client_questions(
        base_response.requirements,
        base_response.ambiguity_flags,
        all_decisions,
    )
    updated_criteria = build_acceptance_criteria(
        base_response.requirements,
        base_response.ambiguity_flags,
        all_decisions,
    )

    candidate = base_response.model_copy(
        update={
            "unresolved_decisions": all_decisions,
            "brief": updated_brief,
            "client_questions": updated_questions,
            "acceptance_criteria": updated_criteria,
        }
    )
    issues = validate_analysis_response(candidate, source, evidence_map)
    if issues:
        logger.warning(
            "Second-pass decision merge failed integrity validation (%s issue(s)); keeping pass-1 output.",
            len(issues),
        )
        logger.debug("Second-pass merge validation details: %s", issues)
        return base_response, 0, filtered_irrelevant

    return candidate, len(added_decisions), filtered_irrelevant


_UNSTATED_OBJECTIVE_FALLBACK = (
    "The overall project objective has not been explicitly stated in the request."
)

# Light stopwords ignored when checking conservative lexical overlap between
# `brief.objective` and `brief.scope_summary` (not a proof of semantic equivalence).
_OBJECTIVE_OVERLAP_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "and",
        "or",
        "to",
        "of",
        "for",
        "with",
        "in",
        "on",
        "at",
        "by",
        "is",
        "are",
        "be",
        "it",
        "its",
        "that",
        "this",
        "as",
        "from",
        "additional",
        "confirmed",
        "scope",
        "includes",
        "include",
        "including",
        "build",
        "create",
        "develop",
        "make",
        "deliver",
        "requested",
        "project",
    }
)


def _content_tokens(text: str) -> set[str]:
    return {
        tok
        for tok in re.findall(r"[a-z0-9]+", text.lower())
        if len(tok) > 1 and tok not in _OBJECTIVE_OVERLAP_STOPWORDS
    }


def _has_excessive_objective_overlap(
    objective: str,
    scope_summary: str,
    confirmed_scope: list[str],
) -> bool:
    """
    Conservatively detect when an LLM-generated objective merely restates the
    scope summary or confirmed scope items using lexical equality, containment,
    or high token overlap. Does NOT claim general semantic-equivalence proof.
    """
    obj_key = _normalize_key(_strip_end_punct(objective))
    summary_key = _normalize_key(_strip_end_punct(scope_summary))
    if not obj_key:
        return True
    if obj_key == summary_key:
        return True
    if any(obj_key == _normalize_key(_strip_end_punct(item)) for item in confirmed_scope):
        return True
    if not confirmed_scope:
        return False
    if obj_key in summary_key and len(obj_key.split()) >= 3:
        return True

    obj_tokens = _content_tokens(objective)
    summary_tokens = _content_tokens(scope_summary)
    if not obj_tokens or not summary_tokens:
        return False

    shared = len(obj_tokens & summary_tokens)
    containment = shared / len(obj_tokens)
    jaccard = shared / len(obj_tokens | summary_tokens)
    return containment >= 0.85 or jaccard >= 0.70


def build_brief(
    llm_output: LLMClassificationOutput,
    requirements: list[Requirement],
    unresolved_decisions: list[UnresolvedDecision],
) -> BriefDraft:
    """Construct the structured BriefDraft strictly from validated items."""
    confirmed_scope = _dedupe_preserve_order(
        [r.statement for r in requirements if r.status == "confirmed"]
    )
    unresolved_fields = _dedupe_preserve_order(
        [r.statement for r in requirements if r.status in ("unclear", "missing")]
        + [d.decision for d in unresolved_decisions]
    )

    project_title = llm_output.project_title.strip() or "Project Request Brief"
    scope_summary = format_scope_summary(confirmed_scope)

    raw_objective = re.sub(r"\s+", " ", llm_output.objective).strip()
    if not raw_objective:
        objective = _UNSTATED_OBJECTIVE_FALLBACK
    else:
        candidate_objective = _ensure_sentence(raw_objective)
        if _has_excessive_objective_overlap(
            candidate_objective, scope_summary, confirmed_scope
        ):
            objective = _UNSTATED_OBJECTIVE_FALLBACK
        else:
            objective = candidate_objective

    return BriefDraft(
        project_title=project_title,
        objective=objective,
        scope_summary=scope_summary,
        confirmed_scope=confirmed_scope,
        unresolved_fields=unresolved_fields,
        assumptions=_dedupe_preserve_order(llm_output.assumptions),
    )


def build_deliverables_checklist(
    requirements: list[Requirement],
) -> list[ChecklistItem]:
    """
    Build a traceable deliverables checklist from confirmed and unclear requirements.
    Missing decisions are intentionally excluded so they are never shown as deliverables.
    """
    checklist: list[ChecklistItem] = []
    seen_items: set[str] = set()

    for req in requirements:
        if req.status == "missing":
            continue
        key = _normalize_key(req.statement)
        if key in seen_items:
            continue
        seen_items.add(key)
        checklist.append(
            ChecklistItem(
                id=f"CHK-{len(checklist) + 1:03d}",
                item=req.statement,
                detail=req.explanation,
                status="ready" if req.status == "confirmed" else "to_confirm",
                source_requirement_id=req.id,
            )
        )

    return checklist


def build_client_questions(
    requirements: list[Requirement],
    ambiguity_flags: list[AmbiguityFlag],
    unresolved_decisions: list[UnresolvedDecision],
) -> list[ClientQuestion]:
    """
    Consolidate, deduplicate, and prioritize client clarification questions
    from unresolved decisions, unclear/missing requirements, and ambiguity flags.
    """
    candidates: list[tuple[Priority, str, str]] = []

    for dec in unresolved_decisions:
        candidates.append((dec.priority, dec.suggested_question, dec.why_it_matters))

    for req in requirements:
        if req.status in ("unclear", "missing") and req.client_question:
            priority: Priority = "high" if req.status == "missing" else "medium"
            candidates.append((priority, req.client_question, req.explanation))

    for flag in ambiguity_flags:
        if flag.clarification_needed.strip():
            candidates.append(("medium", flag.clarification_needed, flag.why_unclear))

    candidates.sort(key=lambda item: _PRIORITY_ORDER.get(item[0], 1))

    questions: list[ClientQuestion] = []
    seen_questions: set[str] = set()

    for priority, question_text, reason in candidates:
        cleaned_q = question_text.strip()
        if not cleaned_q:
            continue
        key = _normalize_key(cleaned_q.rstrip("?.! "))
        if key in seen_questions:
            continue
        seen_questions.add(key)
        questions.append(
            ClientQuestion(
                id=f"Q-{len(questions) + 1:03d}",
                question=cleaned_q,
                reason=reason.strip() or "Clarifies an unresolved detail in the request.",
                priority=priority,
            )
        )

    return questions


MAX_ACCEPTANCE_CRITERIA = 20


def build_acceptance_criteria(
    requirements: list[Requirement],
    ambiguity_flags: list[AmbiguityFlag],
    unresolved_decisions: list[UnresolvedDecision],
    max_total: int = MAX_ACCEPTANCE_CRITERIA,
) -> list[AcceptanceCriterion]:
    """
    Deterministically derive two strictly separated tiers of acceptance criteria:

    1. Explicit (`basis="explicit"`, `requires_confirmation=False`):
       Directly backed by a confirmed requirement and its exact verified evidence_quote.
    2. Suggested (`basis="suggested"`, `requires_confirmation=True`, `evidence_quote=None`):
       Testable proposals tied to open items/confirmed context that require client confirmation.
       Never added to `confirmed_scope` and never satisfy project readiness.
    """
    criteria: list[AcceptanceCriterion] = []
    seen_keys: set[str] = set()

    def _add(item: AcceptanceCriterion) -> None:
        if len(criteria) >= max_total:
            return
        key = _normalize_key(item.criterion)
        if not key or key in seen_keys:
            return
        seen_keys.add(key)
        criteria.append(item)

    has_confirmed = False
    for req in requirements:
        if req.status != "confirmed" or not req.evidence_quote:
            continue
        has_confirmed = True
        statement = _strip_end_punct(req.statement)
        if not statement:
            continue
        _add(
            AcceptanceCriterion(
                id=f"AC-{len(criteria) + 1:03d}",
                criterion=_ensure_sentence(statement),
                basis="explicit",
                source_requirement_id=req.id,
                evidence_quote=req.evidence_quote,
                requires_confirmation=False,
            )
        )

    for req in requirements:
        if req.status != "unclear":
            continue
        statement = _strip_end_punct(req.statement)
        if not statement:
            continue
        _add(
            AcceptanceCriterion(
                id=f"AC-{len(criteria) + 1:03d}",
                criterion=f"Define measurable acceptance conditions for: {statement}.",
                basis="suggested",
                source_requirement_id=None,
                evidence_quote=None,
                requires_confirmation=True,
            )
        )

    for flag in ambiguity_flags:
        term = flag.term.strip()
        if not term:
            continue
        _add(
            AcceptanceCriterion(
                id=f"AC-{len(criteria) + 1:03d}",
                criterion=f"Confirm measurable pass/fail criteria for '{term}' before sign-off.",
                basis="suggested",
                source_requirement_id=None,
                evidence_quote=None,
                requires_confirmation=True,
            )
        )

    for dec in unresolved_decisions:
        decision = _strip_end_punct(dec.decision)
        if not decision:
            continue
        _add(
            AcceptanceCriterion(
                id=f"AC-{len(criteria) + 1:03d}",
                criterion=f"Confirm and document the agreed decision for: {decision}.",
                basis="suggested",
                source_requirement_id=None,
                evidence_quote=None,
                requires_confirmation=True,
            )
        )

    # Concise, neutral baseline proposals only when confirmed scope exists.
    if has_confirmed:
        baseline_proposals = (
            "Agreed deliverables function consistently across the client's target devices and browsers.",
            "User-facing content and media meet the client's agreed completeness and accessibility expectations.",
        )
        for proposal in baseline_proposals:
            _add(
                AcceptanceCriterion(
                    id=f"AC-{len(criteria) + 1:03d}",
                    criterion=proposal,
                    basis="suggested",
                    source_requirement_id=None,
                    evidence_quote=None,
                    requires_confirmation=True,
                )
            )

    return criteria


def validate_analysis_response(
    response: AnalysisResponse,
    source: str,
    evidence_map: dict[str, EvidenceSpan],
) -> list[str]:
    """
    Final independent validation gate across quotes, offsets, IDs, scope purity,
    and checklist-to-requirement traceability.
    """
    issues: list[str] = []

    if response.original_request != source:
        issues.append("original_request does not match the input request exactly.")

    issues.extend(quote_problems(response.model_dump(), source))

    verified_span_texts = {
        span.text
        for span in evidence_map.values()
        if verify_evidence_span(source, span)
    }

    req_by_id: dict[str, Requirement] = {}
    for req in response.requirements:
        if req.id in req_by_id:
            issues.append(f"Duplicate requirement ID: {req.id}.")
        req_by_id[req.id] = req

        if req.status in ("confirmed", "unclear"):
            if req.evidence_quote not in verified_span_texts:
                issues.append(
                    f"Requirement {req.id} quote is not backed by a verified evidence span."
                )

    for flag in response.ambiguity_flags:
        if flag.evidence_quote not in verified_span_texts:
            issues.append(
                f"Ambiguity flag '{flag.term}' quote is not backed by a verified evidence span."
            )

    confirmed_statements = {
        _normalize_key(r.statement)
        for r in response.requirements
        if r.status == "confirmed"
    }
    for scope_item in response.brief.confirmed_scope:
        if _normalize_key(scope_item) not in confirmed_statements:
            issues.append(
                f"Brief confirmed_scope contains unconfirmed item: '{scope_item}'."
            )

    # Enforce the deterministic scope-summary generation contract (note: this
    # guards against synthetic clause attachment and omitted confirmed items,
    # rather than claiming general NLP semantic-equivalence verification).
    if "that includes" in response.brief.scope_summary.lower() and not any(
        "that includes" in item.lower() for item in response.brief.confirmed_scope
    ):
        issues.append(
            "Brief scope_summary contains synthetic nested 'that includes' wording "
            "not present in confirmed_scope."
        )
    expected_summary = format_scope_summary(response.brief.confirmed_scope)
    if response.brief.scope_summary != expected_summary:
        issues.append(
            "Brief scope_summary does not match the deterministic neutral summary "
            "for confirmed_scope."
        )

    seen_checklist_ids: set[str] = set()
    for item in response.deliverables_checklist:
        if item.id in seen_checklist_ids:
            issues.append(f"Duplicate checklist ID: {item.id}.")
        seen_checklist_ids.add(item.id)

        if item.source_requirement_id is None:
            issues.append(f"Checklist item {item.id} is missing source_requirement_id.")
            continue

        source_req = req_by_id.get(item.source_requirement_id)
        if source_req is None:
            issues.append(
                f"Checklist item {item.id} references unknown requirement "
                f"{item.source_requirement_id}."
            )
            continue

        if source_req.status == "missing":
            issues.append(
                f"Checklist item {item.id} must not reference missing requirement "
                f"{source_req.id}."
            )
        elif source_req.status == "confirmed" and item.status != "ready":
            issues.append(
                f"Checklist item {item.id} for confirmed requirement {source_req.id} "
                "must have status 'ready'."
            )
        elif source_req.status == "unclear" and item.status != "to_confirm":
            issues.append(
                f"Checklist item {item.id} for unclear requirement {source_req.id} "
                "must have status 'to_confirm'."
            )

    seen_question_ids: set[str] = set()
    for question in response.client_questions:
        if question.id in seen_question_ids:
            issues.append(f"Duplicate question ID: {question.id}.")
        seen_question_ids.add(question.id)
        if not question.question.strip():
            issues.append(f"Client question {question.id} cannot be empty.")

    seen_ac_ids: set[str] = set()
    for ac in response.acceptance_criteria:
        if ac.id in seen_ac_ids:
            issues.append(f"Duplicate acceptance criterion ID: {ac.id}.")
        seen_ac_ids.add(ac.id)
        if ac.basis == "explicit":
            if ac.requires_confirmation is not False:
                issues.append(
                    f"Explicit acceptance criterion {ac.id} must have requires_confirmation=False."
                )
            source_req = req_by_id.get(ac.source_requirement_id or "")
            if source_req is None:
                issues.append(
                    f"Explicit acceptance criterion {ac.id} references unknown requirement "
                    f"{ac.source_requirement_id}."
                )
                continue
            if source_req.status != "confirmed":
                issues.append(
                    f"Explicit acceptance criterion {ac.id} must reference a confirmed requirement."
                )
            if ac.evidence_quote not in verified_span_texts or ac.evidence_quote not in source:
                issues.append(
                    f"Explicit acceptance criterion {ac.id} quote is not backed by a verified evidence span."
                )
        else:
            if ac.requires_confirmation is not True:
                issues.append(
                    f"Suggested acceptance criterion {ac.id} must have requires_confirmation=True."
                )
            if ac.evidence_quote is not None:
                issues.append(
                    f"Suggested acceptance criterion {ac.id} must not include an evidence_quote."
                )
            if ac.source_requirement_id is not None and ac.source_requirement_id not in req_by_id:
                issues.append(
                    f"Suggested acceptance criterion {ac.id} references unknown requirement "
                    f"{ac.source_requirement_id}."
                )

    return issues


def build_analysis_response(
    llm_output: LLMClassificationOutput,
    source: str,
    evidence_spans: list[EvidenceSpan],
    ambiguity_candidates: list[EvidenceSpan],
) -> tuple[AnalysisResponse | None, list[str], int]:
    """
    Strictly bind Python-extracted exact evidence quotes onto Qwen's classifications,
    verify all rules, and assemble brief, checklist, and prioritized client questions.

    Returns: (validated_response_or_none, validation_issues, rejected_claim_count)
    """
    evidence_map = _build_evidence_map(evidence_spans, ambiguity_candidates)
    issues: list[str] = []
    rejected_count = 0

    requirements: list[Requirement] = []
    seen_req_keys: set[tuple[str, str | None]] = set()

    filtered_missing_count = 0
    for idx, raw_req in enumerate(llm_output.requirements, start=1):
        statement = raw_req.statement.strip()
        if not statement:
            issues.append(f"Requirement {idx} has an empty statement.")
            rejected_count += 1
            continue

        category = _normalize_category(raw_req.category)
        explanation = raw_req.explanation.strip() or (
            "Explicitly requested."
            if raw_req.status == "confirmed"
            else "Needs clarification from the client."
        )
        client_question = (
            raw_req.client_question.strip()
            if raw_req.client_question and raw_req.client_question.strip()
            else None
        )

        if raw_req.status == "missing":
            if raw_req.evidence_id is not None:
                issues.append(
                    f"Missing requirement '{statement}' must have evidence_id set to null "
                    f"(received {raw_req.evidence_id!r})."
                )
                rejected_count += 1
                continue
            if _is_irrelevant_for_request(
                f"{statement} {client_question or ''}", source
            ):
                filtered_missing_count += 1
                logger.debug(
                    "Filtered irrelevant missing requirement for request: %s",
                    statement,
                )
                continue
            evidence_quote = None
        else:
            evidence_quote = _resolve_evidence_quote(
                raw_req.evidence_id, evidence_map, source
            )
            if not evidence_quote:
                issues.append(
                    f"Requirement '{statement}' ({raw_req.status}) must use a valid "
                    f"registered evidence_id (received {raw_req.evidence_id!r})."
                )
                rejected_count += 1
                continue

        dedupe_key = (_normalize_key(statement), evidence_quote)
        if dedupe_key in seen_req_keys:
            continue
        seen_req_keys.add(dedupe_key)

        requirements.append(
            Requirement(
                id=f"REQ-{len(requirements) + 1:03d}",
                category=category,
                statement=statement,
                status=raw_req.status,
                evidence_quote=evidence_quote,
                explanation=explanation,
                client_question=client_question,
            )
        )

    ambiguity_flags: list[AmbiguityFlag] = []
    seen_flags: set[str] = set()

    for raw_flag in llm_output.ambiguity_flags:
        term = raw_flag.term.strip()
        if not term:
            issues.append("Ambiguity flag term cannot be empty.")
            rejected_count += 1
            continue

        evidence_quote = _resolve_evidence_quote(
            raw_flag.evidence_id, evidence_map, source
        )
        if not evidence_quote:
            issues.append(
                f"Ambiguity flag '{term}' must reference a valid registered evidence_id "
                f"(received {raw_flag.evidence_id!r})."
            )
            rejected_count += 1
            continue

        flag_key = _normalize_key(term)
        if flag_key in seen_flags:
            continue
        seen_flags.add(flag_key)

        ambiguity_flags.append(
            AmbiguityFlag(
                term=term,
                evidence_quote=evidence_quote,
                why_unclear=raw_flag.why_unclear.strip()
                or "This term is subjective and needs measurable criteria.",
                clarification_needed=raw_flag.clarification_needed.strip()
                or f"What specifically do you mean by '{term}'?",
            )
        )

    if not requirements:
        issues.append("No evidence-verified requirements were returned.")
        return None, issues, rejected_count

    if issues:
        # Strict validation: do not construct or return a partially validated response.
        return None, issues, rejected_count

    ordered_raw_decisions = sorted(
        enumerate(llm_output.unresolved_decisions),
        key=lambda pair: (_PRIORITY_ORDER.get(pair[1].priority, 1), pair[0]),
    )
    unresolved_decisions: list[UnresolvedDecision] = []
    seen_decisions: set[str] = set()
    seen_decision_questions: set[str] = set()
    filtered_decision_count = 0

    for _idx, raw_dec in ordered_raw_decisions:
        decision = raw_dec.decision.strip()
        if not decision:
            continue
        suggested_q = raw_dec.suggested_question.strip() or f"Could you clarify: {decision}?"
        if _is_irrelevant_for_request(
            f"{decision} {suggested_q}", source
        ):
            filtered_decision_count += 1
            logger.debug(
                "Filtered irrelevant unresolved decision for request: %s",
                decision,
            )
            continue
        dec_key = _question_dedupe_key(decision)
        q_key = _question_dedupe_key(suggested_q)
        if dec_key in seen_decisions or q_key in seen_decision_questions:
            continue
        seen_decisions.add(dec_key)
        seen_decision_questions.add(q_key)
        unresolved_decisions.append(
            UnresolvedDecision(
                decision=decision,
                why_it_matters=raw_dec.why_it_matters.strip()
                or "Affects project scope, estimate, or delivery.",
                suggested_question=suggested_q,
                priority=raw_dec.priority,
            )
        )

    logger.info(
        "build_analysis_summary %s",
        json.dumps(
            {
                "raw_req_confirmed": sum(1 for r in llm_output.requirements if r.status == "confirmed"),
                "raw_req_unclear": sum(1 for r in llm_output.requirements if r.status == "unclear"),
                "raw_req_missing": sum(1 for r in llm_output.requirements if r.status == "missing"),
                "raw_ambiguity_flags": len(llm_output.ambiguity_flags),
                "raw_unresolved_decisions": len(llm_output.unresolved_decisions),
                "filtered_irrelevant_missing": filtered_missing_count,
                "filtered_irrelevant_decisions": filtered_decision_count,
            },
            sort_keys=True,
        ),
    )

    brief = build_brief(llm_output, requirements, unresolved_decisions)
    checklist = build_deliverables_checklist(requirements)
    client_questions = build_client_questions(
        requirements, ambiguity_flags, unresolved_decisions
    )
    acceptance_criteria = build_acceptance_criteria(
        requirements, ambiguity_flags, unresolved_decisions
    )

    response = AnalysisResponse.model_validate(
        {
            "original_request": source,
            "requirements": [r.model_dump() for r in requirements],
            "ambiguity_flags": [f.model_dump() for f in ambiguity_flags],
            "unresolved_decisions": [d.model_dump() for d in unresolved_decisions],
            "brief": brief.model_dump(),
            "deliverables_checklist": [c.model_dump() for c in checklist],
            "client_questions": [q.model_dump() for q in client_questions],
            "acceptance_criteria": [ac.model_dump() for ac in acceptance_criteria],
            "analysis_note": _DEFAULT_ANALYSIS_NOTE,
        }
    )

    final_issues = validate_analysis_response(response, source, evidence_map)
    if final_issues:
        return None, final_issues, rejected_count

    return response, [], rejected_count


def _summarize_raw_evidence_ids(raw_data: dict[str, Any]) -> dict[str, Any]:
    """Summarize evidence_id presence and values from raw Ollama JSON for DEBUG diagnostics."""
    reqs = raw_data.get("requirements")
    flags = raw_data.get("ambiguity_flags")

    req_summary: list[dict[str, Any]] = []
    if isinstance(reqs, list):
        for idx, item in enumerate(reqs, start=1):
            if isinstance(item, dict):
                req_summary.append(
                    {
                        "index": idx,
                        "keys": list(item.keys()),
                        "status": item.get("status"),
                        "has_evidence_id_key": "evidence_id" in item,
                        "evidence_id": item.get("evidence_id"),
                    }
                )
            else:
                req_summary.append({"index": idx, "invalid_type": type(item).__name__})

    flag_summary: list[dict[str, Any]] = []
    if isinstance(flags, list):
        for idx, item in enumerate(flags, start=1):
            if isinstance(item, dict):
                flag_summary.append(
                    {
                        "index": idx,
                        "keys": list(item.keys()),
                        "term": item.get("term"),
                        "has_evidence_id_key": "evidence_id" in item,
                        "evidence_id": item.get("evidence_id"),
                    }
                )
            else:
                flag_summary.append({"index": idx, "invalid_type": type(item).__name__})

    return {
        "top_level_keys": list(raw_data.keys()),
        "requirements": req_summary,
        "ambiguity_flags": flag_summary,
    }


def call_ollama(
    source: str,
    evidence_spans: list[EvidenceSpan],
    ambiguity_candidates: list[EvidenceSpan],
    feedback: str | None = None,
) -> dict[str, Any]:
    """
    Send a compact, ID-grounded classification request to the local Ollama API
    using a per-request constrained JSON schema with required evidence_id enums.
    """
    url = f"{settings.ollama_base_url.rstrip('/')}/api/chat"
    evidence_ids = [span.id for span in evidence_spans]
    ambiguity_ids = [span.id for span in ambiguity_candidates]
    schema = build_ollama_response_schema(evidence_ids, ambiguity_ids)
    user_prompt = build_classification_prompt(
        source, evidence_spans, ambiguity_candidates, feedback
    )

    logger.debug(
        "Evidence spans extracted: %s",
        [(span.id, span.start, span.end, span.text) for span in evidence_spans],
    )
    logger.debug(
        "Ambiguity candidates extracted: %s",
        [(span.id, span.start, span.end, span.text) for span in ambiguity_candidates],
    )
    logger.debug("Classification prompt:\n%s", user_prompt)
    logger.debug("Ollama JSON schema:\n%s", json.dumps(schema, indent=2))

    payload = {
        "model": settings.ollama_model,
        "stream": False,
        "think": False,
        "format": schema,
        "options": {
            "temperature": 0,
            "num_ctx": settings.ollama_num_ctx,
        },
        "messages": [
            {
                "role": "system",
                "content": SYSTEM_INSTRUCTIONS,
            },
            {
                "role": "user",
                "content": user_prompt,
            },
        ],
    }

    call_timeout = effective_call_timeout(settings.ollama_timeout)
    try:
        with httpx.Client(timeout=call_timeout) as client:
            response = client.post(url, json=payload)
            response.raise_for_status()
        result = response.json()

    except httpx.TimeoutException as exc:
        raise AnalyzerFailure(
            "Ollama request timed out. "
            "The model may need more time to generate its response."
        ) from exc

    except httpx.HTTPStatusError as exc:
        logger.exception("Ollama returned an HTTP error.")
        raise AnalyzerFailure(
            f"Ollama returned HTTP {exc.response.status_code}."
        ) from exc

    except httpx.RequestError as exc:
        raise AnalyzerFailure(
            "Cannot connect to Ollama. "
            "Ensure Ollama is running at the configured service."
        ) from exc

    except ValueError as exc:
        raise AnalyzerFailure(
            "Ollama returned an invalid JSON response."
        ) from exc

    content = result.get("message", {}).get("content")
    if not isinstance(content, str) or not content.strip():
        raise AnalyzerFailure("Ollama returned an empty model response.")

    logger.debug("Raw Ollama output:\n%s", content[:4000])

    try:
        data = json.loads(content)
    except json.JSONDecodeError as exc:
        logger.warning(
            "Invalid JSON from Ollama (length=%s, line=%s, col=%s).",
            len(content),
            exc.lineno,
            exc.colno,
        )
        raise AnalyzerFailure("Ollama generated invalid JSON.") from exc

    if not isinstance(data, dict):
        raise AnalyzerFailure("Ollama response must be a JSON object.")

    logger.debug(
        "Raw evidence_id summary: %s",
        json.dumps(_summarize_raw_evidence_ids(data), indent=2),
    )

    return data


def call_ollama_decision_review(
    source: str,
    confirmed_statements: list[str],
    ambiguity_terms: list[str],
) -> dict[str, Any]:
    """Run the focused second-pass decision review against local Ollama."""
    url = f"{settings.ollama_base_url.rstrip('/')}/api/chat"
    schema = build_decision_review_schema()
    user_prompt = build_decision_review_prompt(
        source, confirmed_statements, ambiguity_terms
    )
    payload = {
        "model": settings.ollama_model,
        "stream": False,
        "think": False,
        "format": schema,
        "options": {
            "temperature": 0,
            "num_ctx": settings.ollama_num_ctx,
        },
        "messages": [
            {"role": "system", "content": DECISION_REVIEW_SYSTEM_INSTRUCTIONS},
            {"role": "user", "content": user_prompt},
        ],
    }

    call_timeout = effective_call_timeout(settings.ollama_timeout)
    try:
        with httpx.Client(timeout=call_timeout) as client:
            response = client.post(url, json=payload)
            response.raise_for_status()
        result = response.json()
    except httpx.TimeoutException as exc:
        raise AnalyzerFailure("Ollama decision review timed out.") from exc
    except httpx.HTTPStatusError as exc:
        raise AnalyzerFailure(
            f"Ollama decision review returned HTTP {exc.response.status_code}."
        ) from exc
    except httpx.RequestError as exc:
        raise AnalyzerFailure("Cannot connect to Ollama for decision review.") from exc
    except ValueError as exc:
        raise AnalyzerFailure("Ollama decision review returned invalid JSON.") from exc

    content = result.get("message", {}).get("content")
    if not isinstance(content, str) or not content.strip():
        raise AnalyzerFailure("Ollama decision review returned an empty response.")

    try:
        data = json.loads(content)
    except json.JSONDecodeError as exc:
        raise AnalyzerFailure("Ollama decision review generated invalid JSON.") from exc

    if not isinstance(data, dict):
        raise AnalyzerFailure("Ollama decision review response must be a JSON object.")
    return data


def _run_hybrid_pipeline(source: str, provider: LLMProvider) -> AnalysisResponse:
    """
    Provider-independent hybrid evidence-grounded analysis pipeline:
    1. Validate request text and length.
    2. Python extracts exact verbatim evidence spans and ambiguity candidates.
    3. Configured provider classifies registered evidence IDs, flags ambiguity,
       and spots missing decisions.
    4. Python validates schema, strictly resolves IDs, filters irrelevant generic
       decisions, builds brief/checklist/questions, retries once on validation error,
       and runs final independent integrity validation.
    """
    if not source or not source.strip():
        raise AnalyzerFailure("Project request cannot be empty.")

    if len(source) > settings.max_request_chars:
        raise AnalyzerFailure(
            f"Project request exceeds the {settings.max_request_chars} character limit."
        )

    evidence_spans = extract_evidence_spans(source)
    ambiguity_candidates = extract_ambiguity_candidates(source)
    request_hash = hashlib.sha256(source.encode("utf-8")).hexdigest()[:12]
    valid_ids = ", ".join(
        span.id for span in (*evidence_spans, *ambiguity_candidates)
    )

    def _log_diagnostics(
        attempt: int,
        outcome: str,
        validated_resp: AnalysisResponse | None = None,
        second_pass_ran: bool = False,
        second_pass_outcome: str = "skipped",
        second_pass_added: int = 0,
    ) -> None:
        meta = getattr(provider, "last_call_metadata", None)
        review_meta = getattr(provider, "last_review_metadata", None)
        event: dict[str, Any] = {
            "event": "analysis_diagnostics",
            "request_sha256_prefix": request_hash,
            "request_chars": len(source),
            "provider": provider.name,
            "model": provider.model,
            "prompt_version": PROMPT_VERSION,
            "schema_version": SCHEMA_VERSION,
            "attempt": attempt,
            "evidence_span_count": len(evidence_spans),
            "ambiguity_candidate_count": len(ambiguity_candidates),
            "validation_outcome": outcome,
            "second_pass_ran": second_pass_ran,
            "second_pass_outcome": second_pass_outcome,
            "second_pass_decisions_added": second_pass_added,
        }
        if isinstance(meta, dict) and meta:
            event["response_mode"] = meta.get("response_mode")
            event["system_fingerprint"] = meta.get("system_fingerprint")
            event["finish_reason"] = meta.get("finish_reason")
            event["sampling_params"] = meta.get("sampling_params")
        if isinstance(review_meta, dict) and review_meta:
            event["review_completion_tokens"] = review_meta.get("completion_tokens")
            event["review_prompt_tokens"] = review_meta.get("prompt_tokens")
        if validated_resp is not None:
            event["final_counts"] = {
                "confirmed": sum(1 for r in validated_resp.requirements if r.status == "confirmed"),
                "unclear": sum(1 for r in validated_resp.requirements if r.status == "unclear"),
                "missing": sum(1 for r in validated_resp.requirements if r.status == "missing"),
                "ambiguity_flags": len(validated_resp.ambiguity_flags),
                "unresolved_decisions": len(validated_resp.unresolved_decisions),
                "client_questions": len(validated_resp.client_questions),
            }
        logger.info("analysis_diagnostics %s", json.dumps(event, sort_keys=True))

    feedback: str | None = None
    max_attempts = 2

    with analysis_deadline(settings.analysis_timeout_seconds):
        for attempt in range(1, max_attempts + 1):
            remaining = get_remaining_deadline_seconds()
            if remaining is not None and remaining < MIN_CALL_BUDGET_SECONDS:
                _log_diagnostics(attempt, "deadline_exceeded")
                logger.warning(
                    "Analysis time budget exhausted before attempt %s/%s.",
                    attempt,
                    max_attempts,
                )
                raise AnalyzerFailure(DEADLINE_EXCEEDED_MESSAGE)

            logger.info(
                "Starting hybrid analysis attempt %s/%s using provider=%s model=%s (%s evidence spans, %s ambiguity candidates)",
                attempt,
                max_attempts,
                provider.name,
                provider.model,
                len(evidence_spans),
                len(ambiguity_candidates),
            )

            try:
                raw_data = provider.generate_classification(
                    source, evidence_spans, ambiguity_candidates, feedback
                )
                logger.debug(
                    "Attempt %s raw evidence IDs: %s",
                    attempt,
                    _summarize_raw_evidence_ids(raw_data),
                )
                llm_output = LLMClassificationOutput.model_validate(raw_data)
                logger.debug(
                    "Attempt %s parsed requirement evidence IDs: %s",
                    attempt,
                    [(r.status, r.evidence_id) for r in llm_output.requirements],
                )

                validated, issues, _rejected_count = build_analysis_response(
                    llm_output, source, evidence_spans, ambiguity_candidates
                )

                if issues or validated is None:
                    _log_diagnostics(attempt, "evidence_error")
                    logger.warning(
                        "Evidence validation failed on attempt %s (%s issue(s)).",
                        attempt,
                        len(issues),
                    )
                    logger.debug(
                        "Evidence validation issue details on attempt %s: %s",
                        attempt,
                        issues,
                    )
                    if attempt < max_attempts:
                        remaining = get_remaining_deadline_seconds()
                        if (
                            remaining is not None
                            and remaining < MIN_CALL_BUDGET_SECONDS
                        ):
                            _log_diagnostics(attempt, "deadline_exceeded")
                            raise AnalyzerFailure(DEADLINE_EXCEEDED_MESSAGE)
                        feedback = (
                            "\n".join(f"- {issue}" for issue in issues)
                            + f"\n\nUse ONLY these valid evidence IDs: {valid_ids}\n"
                            "Set evidence_id to null when status is 'missing'."
                        )
                        continue

                    raise AnalyzerFailure(
                        "Evidence validation failed after all retry attempts: "
                        + " | ".join(issues)
                    )

                # Focused, domain-agnostic second pass ONLY when pass 1 returned zero
                # missing requirements and zero unresolved decisions.
                second_pass_ran = False
                second_pass_outcome = "skipped"
                second_pass_added = 0
                needs_review = not validated.unresolved_decisions and not any(
                    r.status == "missing" for r in validated.requirements
                )
                if needs_review and hasattr(provider, "generate_decision_review"):
                    remaining = get_remaining_deadline_seconds()
                    if (
                        remaining is not None
                        and remaining < MIN_CALL_BUDGET_SECONDS
                    ):
                        second_pass_outcome = "skipped_budget_exhausted"
                        logger.warning(
                            "Skipping second-pass decision review because analysis time "
                            "budget is exhausted; keeping verified pass-1 output."
                        )
                    else:
                        second_pass_ran = True
                        try:
                            confirmed_stmts = [
                                r.statement
                                for r in validated.requirements
                                if r.status == "confirmed"
                            ]
                            amb_terms = [f.term for f in validated.ambiguity_flags]
                            raw_review = provider.generate_decision_review(
                                source, confirmed_stmts, amb_terms
                            )
                            review_output = LLMDecisionReviewOutput.model_validate(
                                raw_review
                            )
                            evidence_map = _build_evidence_map(
                                evidence_spans, ambiguity_candidates
                            )
                            (
                                validated,
                                second_pass_added,
                                _filtered,
                            ) = merge_review_decisions(
                                validated, review_output, source, evidence_map
                            )
                            second_pass_outcome = "passed"
                        except (
                            ProviderFailure,
                            ProviderNotConfigured,
                            AnalyzerFailure,
                            ValidationError,
                        ) as exc:
                            second_pass_outcome = "failed_kept_pass1"
                            logger.warning(
                                "Second-pass decision review failed (%s); keeping verified pass-1 output.",
                                type(exc).__name__,
                            )
                            logger.debug(
                                "Second-pass failure detail: %s",
                                exc,
                            )

                _log_diagnostics(
                    attempt,
                    "passed",
                    validated,
                    second_pass_ran=second_pass_ran,
                    second_pass_outcome=second_pass_outcome,
                    second_pass_added=second_pass_added,
                )
                logger.info(
                    "Hybrid analysis completed cleanly on attempt %s using provider=%s.",
                    attempt,
                    provider.name,
                )
                return validated

            except ValidationError as exc:
                _log_diagnostics(attempt, "schema_error")
                error_summary = [
                    {"loc": err.get("loc"), "type": err.get("type")}
                    for err in exc.errors(include_input=False)
                ]
                logger.warning(
                    "LLM schema validation failed on attempt %s (%s error(s)): %s",
                    attempt,
                    len(error_summary),
                    error_summary,
                )
                logger.debug(
                    "LLM schema validation detail on attempt %s: %s",
                    attempt,
                    exc,
                )
                if attempt == max_attempts:
                    raise AnalyzerFailure(
                        "Generated response failed schema validation: " + str(exc)
                    ) from exc

                feedback = (
                    "Your previous JSON did not match the required schema:\n"
                    f"{str(exc)[:1500]}\n"
                    f"Use ONLY these valid evidence IDs: {valid_ids}"
                )

            except ProviderNotConfigured as exc:
                raise AnalyzerNotConfigured(str(exc)) from exc

            except ProviderFailure as exc:
                raise AnalyzerFailure(str(exc)) from exc

            except (AnalyzerNotConfigured, AnalyzerFailure):
                raise

            except Exception as exc:
                logger.exception("Unexpected analysis error.")
                raise AnalyzerFailure(
                    "Unexpected error during project analysis."
                ) from exc

    raise AnalyzerFailure("Analysis failed after all retry attempts.")


def analyze_with_ollama(source: str) -> AnalysisResponse:
    """Run the hybrid pipeline using the local Ollama provider."""
    provider_name = settings.llm_provider.strip().lower()
    if provider_name != "ollama":
        raise AnalyzerNotConfigured(
            f"Unsupported LLM provider for analyze_with_ollama: {settings.llm_provider.strip()}"
        )
    try:
        provider = create_provider(
            "ollama",
            ollama_call_fn=call_ollama,
            ollama_review_fn=call_ollama_decision_review,
        )
    except ProviderNotConfigured as exc:
        raise AnalyzerNotConfigured(str(exc)) from exc
    return _run_hybrid_pipeline(source, provider)


def analyze_with_groq(source: str) -> AnalysisResponse:
    """Run the hybrid pipeline using the hosted Groq provider (no fallback)."""
    try:
        provider = create_provider("groq")
    except ProviderNotConfigured as exc:
        raise AnalyzerNotConfigured(str(exc)) from exc
    return _run_hybrid_pipeline(source, provider)


def analyze_request(source: str) -> AnalysisResponse:
    """Provider-independent entry point for the API (no silent fallback)."""
    try:
        provider = create_provider(
            settings.llm_provider,
            ollama_call_fn=call_ollama,
            ollama_review_fn=call_ollama_decision_review,
        )
    except ProviderNotConfigured as exc:
        raise AnalyzerNotConfigured(str(exc)) from exc
    return _run_hybrid_pipeline(source, provider)
