import json
import logging
from typing import Any

import httpx
from pydantic import ValidationError

from .config import settings
from .evidence import (
    EvidenceSpan,
    extract_ambiguity_candidates,
    extract_evidence_spans,
    find_exact_quote,
)
from .prompts import SYSTEM_INSTRUCTIONS, build_classification_prompt
from .schemas import (
    AmbiguityFlag,
    AnalysisResponse,
    BriefDraft,
    ChecklistItem,
    ClientQuestion,
    LLMClassificationOutput,
    Requirement,
    UnresolvedDecision,
)


logger = logging.getLogger("briefready.analyzer")

_PRIORITY_ORDER = {"high": 0, "medium": 1, "low": 2}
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
    """Resolve an LLM-supplied evidence_id to an exact verbatim source substring."""
    if not raw_id or not isinstance(raw_id, str):
        return None

    cleaned = raw_id.strip()
    if not cleaned:
        return None

    span = evidence_map.get(cleaned.upper())
    if span is not None:
        return span.text

    # Fallback only if the model pasted a literal substring of source into evidence_id.
    return find_exact_quote(cleaned, source)


def _dedupe_preserve_order(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        cleaned = item.strip()
        if not cleaned:
            continue
        key = cleaned.lower()
        if key in seen:
            continue
        seen.add(key)
        result.append(cleaned)
    return result


def build_analysis_response(
    llm_output: LLMClassificationOutput,
    source: str,
    evidence_spans: list[EvidenceSpan],
    ambiguity_candidates: list[EvidenceSpan],
) -> tuple[AnalysisResponse | None, list[str], int]:
    """
    Bind Python-extracted exact evidence quotes onto Qwen's classifications,
    verify all rules, reject unsupported claims, and deterministically assemble
    the brief, checklist, and prioritized client questions.

    Returns: (validated_response_or_none, retry_issues, rejected_claim_count)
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

        category = raw_req.category.strip() or "Functional"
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
            if raw_req.evidence_id and raw_req.evidence_id.strip():
                issues.append(
                    f"Missing requirement '{statement}' must have evidence_id set to null."
                )
            evidence_quote = None
        else:
            evidence_quote = _resolve_evidence_quote(
                raw_req.evidence_id, evidence_map, source
            )
            if not evidence_quote:
                issues.append(
                    f"Requirement '{statement}' ({raw_req.status}) must use a valid "
                    f"evidence_id (received {raw_req.evidence_id!r})."
                )
                rejected_count += 1
                continue

        dedupe_key = (statement.lower(), evidence_quote)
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
            continue

        evidence_quote = _resolve_evidence_quote(
            raw_flag.evidence_id, evidence_map, source
        ) or find_exact_quote(term, source)

        if not evidence_quote:
            issues.append(
                f"Ambiguity flag '{term}' must reference a valid evidence_id or exact source term."
            )
            rejected_count += 1
            continue

        flag_key = term.lower()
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

    unresolved_decisions: list[UnresolvedDecision] = []
    seen_decisions: set[str] = set()

    for raw_dec in llm_output.unresolved_decisions:
        decision = raw_dec.decision.strip()
        if not decision or decision.lower() in seen_decisions:
            continue
        seen_decisions.add(decision.lower())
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

    confirmed_scope = _dedupe_preserve_order(
        [r.statement for r in requirements if r.status == "confirmed"]
    )
    unresolved_fields = _dedupe_preserve_order(
        [r.statement for r in requirements if r.status in ("unclear", "missing")]
        + [d.decision for d in unresolved_decisions]
    )

    project_title = llm_output.project_title.strip() or "Project Request Brief"
    objective = llm_output.objective.strip() or (
        confirmed_scope[0]
        if confirmed_scope
        else "Clarify the requested project scope before implementation."
    )
    scope_summary = (
        " ".join(confirmed_scope)
        if confirmed_scope
        else "No confirmed scope items were identified yet. Clarify open questions before building."
    )

    brief = BriefDraft(
        project_title=project_title,
        objective=objective,
        scope_summary=scope_summary,
        confirmed_scope=confirmed_scope,
        unresolved_fields=unresolved_fields,
        assumptions=_dedupe_preserve_order(llm_output.assumptions),
    )

    checklist: list[ChecklistItem] = []
    for req in requirements:
        if req.status == "missing":
            continue
        checklist.append(
            ChecklistItem(
                id=f"CHK-{len(checklist) + 1:03d}",
                item=req.statement,
                detail=req.explanation,
                status="ready" if req.status == "confirmed" else "to_confirm",
                source_requirement_id=req.id,
            )
        )

    raw_questions: list[tuple[str, str, str]] = []
    for dec in unresolved_decisions:
        raw_questions.append((dec.priority, dec.suggested_question, dec.why_it_matters))
    for req in requirements:
        if req.status in ("unclear", "missing") and req.client_question:
            priority = "high" if req.status == "missing" else "medium"
            raw_questions.append((priority, req.client_question, req.explanation))

    raw_questions.sort(key=lambda item: _PRIORITY_ORDER.get(item[0], 1))

    client_questions: list[ClientQuestion] = []
    seen_questions: set[str] = set()
    for priority, question_text, reason in raw_questions:
        cleaned_q = question_text.strip()
        if not cleaned_q or cleaned_q.lower() in seen_questions:
            continue
        seen_questions.add(cleaned_q.lower())
        client_questions.append(
            ClientQuestion(
                id=f"Q-{len(client_questions) + 1:03d}",
                question=cleaned_q,
                reason=reason,
                priority=priority,  # type: ignore[arg-type]
            )
        )

    note = _DEFAULT_ANALYSIS_NOTE
    if rejected_count > 0:
        plural = "s" if rejected_count != 1 else ""
        note = (
            f"{_DEFAULT_ANALYSIS_NOTE} "
            f"({rejected_count} unsupported claim{plural} without valid source evidence were removed.)"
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
            "analysis_note": note,
        }
    )

    return response, issues, rejected_count


def call_ollama(
    source: str,
    evidence_spans: list[EvidenceSpan],
    ambiguity_candidates: list[EvidenceSpan],
    feedback: str | None = None,
) -> dict[str, Any]:
    """
    Send a compact, ID-grounded classification request to the local Ollama API.
    """
    url = f"{settings.ollama_base_url.rstrip('/')}/api/chat"

    payload = {
        "model": settings.ollama_model,
        "stream": False,
        "think": False,
        "format": LLMClassificationOutput.model_json_schema(),
        "options": {
            "temperature": 0,
        },
        "messages": [
            {
                "role": "system",
                "content": SYSTEM_INSTRUCTIONS,
            },
            {
                "role": "user",
                "content": build_classification_prompt(
                    source, evidence_spans, ambiguity_candidates, feedback
                ),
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
            "Ensure Ollama is running at the configured URL."
        ) from exc

    except ValueError as exc:
        raise AnalyzerFailure(
            "Ollama returned an invalid JSON response."
        ) from exc

    content = result.get("message", {}).get("content")
    if not isinstance(content, str) or not content.strip():
        raise AnalyzerFailure("Ollama returned an empty model response.")

    logger.debug("Raw Ollama output: %s", content[:2000])

    try:
        data = json.loads(content)
    except json.JSONDecodeError as exc:
        logger.warning("Invalid JSON from Ollama: %s", content[:500])
        raise AnalyzerFailure("Ollama generated invalid JSON.") from exc

    if not isinstance(data, dict):
        raise AnalyzerFailure("Ollama response must be a JSON object.")

    return data


def analyze_with_ollama(source: str) -> AnalysisResponse:
    """
    Hybrid evidence-grounded analysis pipeline:
    1. Python extracts exact verbatim source phrases with IDs and offsets.
    2. Qwen3 classifies those phrase IDs, flags ambiguity, and spots missing decisions.
    3. Python binds exact quotes back from IDs, rejects unsupported claims, and validates schema.
    """
    if settings.llm_provider.lower() != "ollama":
        raise AnalyzerNotConfigured(
            f"Unsupported LLM provider: {settings.llm_provider}"
        )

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
            "Starting hybrid analysis attempt %s/%s using model %s (%s evidence spans)",
            attempt,
            max_attempts,
            settings.ollama_model,
            len(evidence_spans),
        )

        try:
            raw_data = call_ollama(
                source, evidence_spans, ambiguity_candidates, feedback
            )
            llm_output = LLMClassificationOutput.model_validate(raw_data)

            validated, issues, rejected_count = build_analysis_response(
                llm_output, source, evidence_spans, ambiguity_candidates
            )

            if issues and attempt < max_attempts:
                logger.warning(
                    "Evidence binding issues on attempt %s: %s",
                    attempt,
                    issues,
                )
                feedback = (
                    "\n".join(f"- {issue}" for issue in issues)
                    + f"\n\nUse ONLY these valid evidence IDs: {valid_ids}\n"
                    "Set evidence_id to null when status is 'missing'."
                )
                continue

            if validated is None:
                raise AnalyzerFailure(
                    "Evidence validation failed: " + " | ".join(issues)
                )

            # Final independent exact-quote check across the assembled public response.
            final_issues = quote_problems(validated.model_dump(), source)
            if final_issues:
                raise AnalyzerFailure(
                    "Final evidence check failed: " + " | ".join(final_issues)
                )

            if rejected_count:
                logger.warning(
                    "Completed analysis on attempt %s with %s unsupported claim(s) rejected.",
                    attempt,
                    rejected_count,
                )
            else:
                logger.info(
                    "Hybrid analysis completed cleanly on attempt %s.", attempt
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

        except AnalyzerFailure:
            raise

        except Exception as exc:
            logger.exception("Unexpected analysis error.")
            raise AnalyzerFailure(
                "Unexpected error during project analysis."
            ) from exc

    raise AnalyzerFailure("Analysis failed after all retry attempts.")


def analyze_request(source: str) -> AnalysisResponse:
    """Provider-independent entry point for the API."""
    provider = settings.llm_provider.lower()

    if provider == "ollama":
        return analyze_with_ollama(source)

    raise AnalyzerNotConfigured(
        f"LLM provider '{provider}' is not supported."
    )
