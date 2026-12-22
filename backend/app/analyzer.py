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
from .prompts import SYSTEM_INSTRUCTIONS, build_classification_prompt
from .providers import (
    LLMProvider,
    ProviderFailure,
    ProviderNotConfigured,
    create_provider,
)
from .schemas import (
    ALLOWED_CATEGORIES,
    AmbiguityFlag,
    AnalysisResponse,
    BriefDraft,
    ChecklistItem,
    ClientQuestion,
    LLMClassificationOutput,
    Priority,
    Requirement,
    UnresolvedDecision,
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
    Build a readable, properly punctuated natural-language scope summary
    from deduplicated confirmed requirement statements.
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

    # Naturally fold trailing "Include X", "Include Y" clauses onto the lead statement.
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

    parts: list[str] = []
    if included_clauses:
        parts.append(f"{lead} that includes {_join_natural_list(included_clauses)}.")
    else:
        parts.append(_ensure_sentence(lead))

    parts.extend(other_sentences)
    return " ".join(parts)


# Conservative, product-relevant missing decisions applied ONLY when the LLM
# returned zero missing requirements and zero unresolved decisions.
# Never added to confirmed_scope or deliverables_checklist.
_DECISION_RULES: tuple[dict[str, Any], ...] = (
    {
        "when_source": re.compile(r"\bportfolio\b", re.IGNORECASE),
        "skip_if_source": re.compile(
            r"\b(?:audience|recruiters?|employers?|hiring|target users?)\b",
            re.IGNORECASE,
        ),
        "skip_if_covered": re.compile(r"\b(?:audience|recruiter|employer|visitor|reader)\b", re.IGNORECASE),
        "decision": "Target audience",
        "why_it_matters": "Shapes tone, hierarchy, and which projects to highlight first.",
        "suggested_question": "Who is the primary audience for this portfolio (e.g., recruiters, freelance clients, or peers)?",
        "priority": "high",
    },
    {
        "when_source": re.compile(r"\babout\b", re.IGNORECASE),
        "require_source": re.compile(r"\bportfolio\b", re.IGNORECASE),
        "skip_if_source": re.compile(
            r"\b(?:bio|biography|resume|cv|experience|skills|education|story)\b",
            re.IGNORECASE,
        ),
        "skip_if_covered": re.compile(r"\babout\b|\bbio\b|\bresume\b|\bexperience\b", re.IGNORECASE),
        "decision": "About page content",
        "why_it_matters": "Determines page layout, copy length, and media assets needed.",
        "suggested_question": "What content should appear on the About page (e.g., bio, skills, resume download, or photo)?",
        "priority": "high",
    },
    {
        "when_source": re.compile(r"\b(?:projects?|gallery)\b", re.IGNORECASE),
        "require_source": re.compile(r"\bportfolio\b", re.IGNORECASE),
        "skip_if_source": re.compile(
            r"\b(?:case stud\w*|metadata|screenshots?|live demo|github|links?|categor\w*|filter\w*|tech stack)\b",
            re.IGNORECASE,
        ),
        "skip_if_covered": re.compile(r"\bproject\w*\b|\bgallery\b|\bmetadata\b|\bcase stud\w*\b", re.IGNORECASE),
        "decision": "Project details and metadata",
        "why_it_matters": "Defines the card layout, detail views, and content structure for the gallery.",
        "suggested_question": "How many projects will be showcased, and what details should each entry include (title, summary, tech stack, images, or links)?",
        "priority": "high",
    },
    {
        "when_source": re.compile(r"\bportfolio\b", re.IGNORECASE),
        "skip_if_source": re.compile(
            r"\b(?:contact|email|form|inquiry|linkedin|social|calendly|phone)\b",
            re.IGNORECASE,
        ),
        "skip_if_covered": re.compile(r"\bcontact\b|\binquir\w*\b|\bemail\b|\bsocial\b", re.IGNORECASE),
        "decision": "Contact functionality",
        "why_it_matters": "Clarifies whether visitors need a way to reach out and whether backend/form handling is required.",
        "suggested_question": "Should the site include a contact option (e.g., contact form, email link, or social links)?",
        "priority": "medium",
    },
    {
        "when_source": re.compile(r"\bportfolio\b", re.IGNORECASE),
        "skip_if_source": re.compile(
            r"\b(?:minimal|dark theme|light theme|brand|colors?|colours?|fonts?|typography|figma|wireframe|reference)\b",
            re.IGNORECASE,
        ),
        "skip_if_covered": re.compile(r"\bdesign\b|\bvisual\b|\bstyle\b|\bbrand\b|\bcolor\b|\breference\b|\bmodern\b", re.IGNORECASE),
        "decision": "Design direction",
        "why_it_matters": "Sets visual style, typography, and layout expectations before design begins.",
        "suggested_question": "Do you have a preferred visual style, color palette, or reference websites for the design?",
        "priority": "medium",
    },
)


def derive_missing_decisions(
    source: str,
    requirements: list[Requirement],
    ambiguity_flags: list[AmbiguityFlag],
    existing_decisions: list[UnresolvedDecision],
) -> list[UnresolvedDecision]:
    """
    Provide deterministic, product-relevant missing decisions ONLY when the model
    returned no missing requirements and no unresolved decisions at all.
    Never promotes inferred items into confirmed scope.
    """
    has_missing_req = any(r.status == "missing" for r in requirements)
    if has_missing_req or existing_decisions:
        return []

    coverage_corpus = " ".join(
        [
            *[r.statement for r in requirements if r.status != "confirmed"],
            *[r.client_question or "" for r in requirements],
            *[f.term for f in ambiguity_flags],
            *[f.clarification_needed for f in ambiguity_flags],
            *[d.decision for d in existing_decisions],
            *[d.suggested_question for d in existing_decisions],
        ]
    )

    derived: list[UnresolvedDecision] = []
    for rule in _DECISION_RULES:
        if "require_source" in rule and not rule["require_source"].search(source):
            continue
        if not rule["when_source"].search(source):
            continue
        if rule["skip_if_source"].search(source):
            continue
        if rule["skip_if_covered"].search(coverage_corpus):
            continue
        if _is_irrelevant_for_request(
            f"{rule['decision']} {rule['suggested_question']}", source
        ):
            continue
        derived.append(
            UnresolvedDecision(
                decision=rule["decision"],
                why_it_matters=rule["why_it_matters"],
                suggested_question=rule["suggested_question"],
                priority=rule["priority"],
            )
        )
        if len(derived) >= 5:
            break

    return derived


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

    raw_objective = llm_output.objective.strip()
    if raw_objective:
        objective = _ensure_sentence(raw_objective)
    elif confirmed_scope:
        objective = _ensure_sentence(confirmed_scope[0])
    else:
        objective = "Clarify the requested project scope before implementation."

    # Avoid verbatim duplication between objective and scope_summary when possible.
    if (
        raw_objective
        and _normalize_key(objective) == _normalize_key(scope_summary)
        and len(confirmed_scope) == 1
    ):
        objective = _ensure_sentence(f"Deliver the requested project: {_lowercase_first_if_safe(_strip_end_punct(confirmed_scope[0]))}")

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
                logger.info(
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

    unresolved_decisions: list[UnresolvedDecision] = []
    seen_decisions: set[str] = set()

    for raw_dec in llm_output.unresolved_decisions:
        decision = raw_dec.decision.strip()
        if not decision:
            continue
        if _is_irrelevant_for_request(
            f"{decision} {raw_dec.suggested_question}", source
        ):
            logger.info(
                "Filtered irrelevant unresolved decision for request: %s",
                decision,
            )
            continue
        dec_key = _normalize_key(decision)
        if dec_key in seen_decisions:
            continue
        seen_decisions.add(dec_key)
        unresolved_decisions.append(
            UnresolvedDecision(
                decision=decision,
                why_it_matters=raw_dec.why_it_matters.strip()
                or "Affects project scope, estimate, or delivery.",
                suggested_question=raw_dec.suggested_question.strip()
                or f"Could you clarify: {decision}?",
                priority=raw_dec.priority,
            )
        )

    # When the LLM omits all missing decisions for a terse request, derive up to 5
    # conservative, product-relevant decisions (never added to confirmed_scope).
    if not unresolved_decisions and not any(r.status == "missing" for r in requirements):
        unresolved_decisions.extend(
            derive_missing_decisions(
                source, requirements, ambiguity_flags, unresolved_decisions
            )
        )

    brief = build_brief(llm_output, requirements, unresolved_decisions)
    checklist = build_deliverables_checklist(requirements)
    client_questions = build_client_questions(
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

    try:
        with httpx.Client(timeout=settings.ollama_timeout) as client:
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
        logger.warning("Invalid JSON from Ollama: %s", content[:500])
        raise AnalyzerFailure("Ollama generated invalid JSON.") from exc

    if not isinstance(data, dict):
        raise AnalyzerFailure("Ollama response must be a JSON object.")

    logger.debug(
        "Raw evidence_id summary: %s",
        json.dumps(_summarize_raw_evidence_ids(data), indent=2),
    )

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
    valid_ids = ", ".join(
        span.id for span in (*evidence_spans, *ambiguity_candidates)
    )

    feedback: str | None = None
    max_attempts = 2

    for attempt in range(1, max_attempts + 1):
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
                logger.warning(
                    "Evidence validation failed on attempt %s: %s",
                    attempt,
                    issues,
                )
                if attempt < max_attempts:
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

            logger.info(
                "Hybrid analysis completed cleanly on attempt %s using provider=%s.",
                attempt,
                provider.name,
            )
            return validated

        except ValidationError as exc:
            logger.warning(
                "LLM schema validation failed on attempt %s: %s",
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
        provider = create_provider("ollama", ollama_call_fn=call_ollama)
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
            settings.llm_provider, ollama_call_fn=call_ollama
        )
    except ProviderNotConfigured as exc:
        raise AnalyzerNotConfigured(str(exc)) from exc
    return _run_hybrid_pipeline(source, provider)
