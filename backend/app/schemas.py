from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from .config import settings


Status = Literal["confirmed", "unclear", "missing"]
Priority = Literal["high", "medium", "low"]
SCHEMA_VERSION = "strict-enum-v2"

# Centralized PDF export resource bounds (generous enough for all valid BriefReady outputs).
MAX_PDF_REQUIREMENTS = 100
MAX_PDF_AMBIGUITY_FLAGS = 100
MAX_PDF_UNRESOLVED_DECISIONS = 50
MAX_PDF_CHECKLIST_ITEMS = 100
MAX_PDF_COMPLETED_CHECKLIST_IDS = 100
MAX_PDF_CLIENT_QUESTIONS = 100
MAX_PDF_CLARIFICATIONS = 50
MAX_PDF_DECISION_ID_CHARS = 128
MAX_PDF_QUESTION_CHARS = 2000
MAX_PDF_ANSWER_CHARS = 12000
MAX_PDF_TIMESTAMP_CHARS = 64
MAX_PDF_NOTE_CHARS = 1000
MAX_PDF_BRIEF_LIST_ITEMS = 100
MAX_PDF_BRIEF_TITLE_CHARS = 300
MAX_PDF_BRIEF_TEXT_CHARS = 12000
MAX_PDF_BRIEF_ITEM_CHARS = 2000
MAX_PDF_CHECKLIST_ID_CHARS = 64
MAX_PDF_ACCEPTANCE_CRITERIA = 20
MAX_PDF_CRITERION_CHARS = 1000

ALLOWED_CATEGORIES: tuple[str, ...] = (
    "Functional",
    "Non-Functional",
    "Design",
    "Integration",
    "Timeline",
    "Scope",
    "Delivery",
    "Security",
    "Performance",
)


class AnalyzeRequest(BaseModel):
    request_text: str = Field(min_length=12, max_length=settings.max_request_chars)

    @field_validator("request_text")
    @classmethod
    def strip_request(cls, value: str) -> str:
        value = value.strip()

        if len(value) < 12:
            raise ValueError(
                "Please paste a project request containing at least 12 characters."
            )

        if len(value) > settings.max_request_chars:
            raise ValueError(
                f"Project request exceeds the {settings.max_request_chars} character limit."
            )

        return value


# ---------------------------------------------------------------------------
# Public API response models (evidence-verified, frontend-compatible)
# ---------------------------------------------------------------------------


class Requirement(BaseModel):
    id: str
    category: str
    statement: str
    status: Status
    evidence_quote: str | None = None
    explanation: str
    client_question: str | None = None

    @model_validator(mode="after")
    def status_evidence_rule(self):
        if self.status in ("confirmed", "unclear"):
            if not self.evidence_quote or not self.evidence_quote.strip():
                raise ValueError(
                    f"Requirement {self.id} ({self.status}) needs a non-empty evidence_quote."
                )
        elif self.status == "missing" and self.evidence_quote is not None:
            raise ValueError(
                f"Missing requirement {self.id} must have evidence_quote set to null."
            )
        return self


class AmbiguityFlag(BaseModel):
    term: str
    evidence_quote: str
    why_unclear: str
    clarification_needed: str


class UnresolvedDecision(BaseModel):
    decision: str
    why_it_matters: str
    suggested_question: str
    priority: Priority


class BriefDraft(BaseModel):
    project_title: str
    objective: str
    scope_summary: str
    confirmed_scope: list[str] = Field(default_factory=list)
    unresolved_fields: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)


class ChecklistItem(BaseModel):
    id: str
    item: str
    detail: str
    status: Literal["ready", "to_confirm"] = "ready"
    source_requirement_id: str | None = None


class ClientQuestion(BaseModel):
    id: str
    question: str
    reason: str
    priority: Priority


class AcceptanceCriterion(BaseModel):
    id: str
    criterion: str
    basis: Literal["explicit", "suggested"]
    source_requirement_id: str | None = None
    evidence_quote: str | None = None
    requires_confirmation: bool = True

    @model_validator(mode="after")
    def validate_basis_rules(self):
        if not self.criterion or not self.criterion.strip():
            raise ValueError(f"Acceptance criterion {self.id} cannot be empty.")

        if self.basis == "explicit":
            if self.requires_confirmation is not False:
                raise ValueError(
                    f"Explicit acceptance criterion {self.id} must have requires_confirmation=False."
                )
            if not self.source_requirement_id or not self.source_requirement_id.strip():
                raise ValueError(
                    f"Explicit acceptance criterion {self.id} requires source_requirement_id."
                )
            if not self.evidence_quote or not self.evidence_quote.strip():
                raise ValueError(
                    f"Explicit acceptance criterion {self.id} requires a non-empty evidence_quote."
                )
        else:
            if self.requires_confirmation is not True:
                raise ValueError(
                    f"Suggested acceptance criterion {self.id} must have requires_confirmation=True."
                )
            if self.evidence_quote is not None:
                raise ValueError(
                    f"Suggested acceptance criterion {self.id} must have evidence_quote set to null."
                )
        return self


class AnalysisResponse(BaseModel):
    original_request: str
    requirements: list[Requirement]
    ambiguity_flags: list[AmbiguityFlag]
    unresolved_decisions: list[UnresolvedDecision]
    brief: BriefDraft
    deliverables_checklist: list[ChecklistItem]
    client_questions: list[ClientQuestion]
    acceptance_criteria: list[AcceptanceCriterion] = Field(default_factory=list)
    analysis_note: str = (
        "AI-generated draft. Review and confirm all details with the client."
    )

    @model_validator(mode="after")
    def verify_quotes(self):
        req_by_id = {item.id: item for item in self.requirements}
        for item in self.requirements:
            if (
                item.evidence_quote is not None
                and item.evidence_quote not in self.original_request
            ):
                raise ValueError(
                    f"Evidence for {item.id} is not an exact source quotation."
                )
        for flag in self.ambiguity_flags:
            if (
                not flag.evidence_quote.strip()
                or flag.evidence_quote not in self.original_request
            ):
                raise ValueError(
                    f"Ambiguity evidence for {flag.term} is not an exact source quotation."
                )
        for ac in self.acceptance_criteria:
            if ac.basis == "explicit":
                source_req = req_by_id.get(ac.source_requirement_id or "")
                if source_req is None:
                    raise ValueError(
                        f"Explicit acceptance criterion {ac.id} references unknown requirement "
                        f"{ac.source_requirement_id}."
                    )
                if source_req.status != "confirmed":
                    raise ValueError(
                        f"Explicit acceptance criterion {ac.id} must reference a confirmed requirement, "
                        f"not {source_req.status}."
                    )
                if ac.evidence_quote not in self.original_request:
                    raise ValueError(
                        f"Evidence for acceptance criterion {ac.id} is not an exact source quotation."
                    )
            elif ac.source_requirement_id is not None and ac.source_requirement_id not in req_by_id:
                raise ValueError(
                    f"Suggested acceptance criterion {ac.id} references unknown requirement "
                    f"{ac.source_requirement_id}."
                )
        return self


# ---------------------------------------------------------------------------
# Compact LLM intermediate models (reference Python-extracted evidence IDs)
# ---------------------------------------------------------------------------


class LLMRequirement(BaseModel):
    status: Status = Field(description="confirmed, unclear, or missing.")
    evidence_id: str | None = Field(
        ...,
        description=(
            "Required field. Use a valid E# ID (e.g. 'E1') for confirmed/unclear; "
            "null ONLY for missing."
        ),
    )
    category: str = Field(
        default="Functional",
        description=(
            "Category: Functional, Non-Functional, Design, Integration, "
            "Timeline, Scope, Delivery, Security, or Performance."
        ),
    )
    statement: str = Field(description="Clear, concise, actionable requirement statement.")
    explanation: str = Field(description="Brief reason for this classification.")
    client_question: str | None = Field(
        default=None,
        description="Concise question for unclear/missing items; null if confirmed.",
    )

    @model_validator(mode="after")
    def validate_evidence_id_rules(self):
        if self.status in ("confirmed", "unclear"):
            if not isinstance(self.evidence_id, str) or not self.evidence_id.strip():
                raise ValueError(
                    f"Requirement '{self.statement}' ({self.status}) requires a "
                    "non-empty registered evidence_id."
                )
        elif self.status == "missing" and self.evidence_id is not None:
            raise ValueError(
                f"Missing requirement '{self.statement}' must have evidence_id set to null."
            )
        return self


class LLMAmbiguityFlag(BaseModel):
    evidence_id: str = Field(
        ...,
        min_length=1,
        description=(
            "Required non-null registered ID from detected vague terms ('A1') "
            "or evidence spans ('E1')."
        ),
    )
    term: str = Field(description="The vague or subjective word/phrase.")
    why_unclear: str = Field(description="Why this wording is ambiguous in context.")
    clarification_needed: str = Field(
        description="Specific question or measurable criteria needed from the client."
    )

    @field_validator("evidence_id")
    @classmethod
    def require_non_blank_evidence_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Ambiguity flag evidence_id cannot be blank.")
        return cleaned


class LLMUnresolvedDecision(BaseModel):
    decision: str = Field(description="Important decision not settled in the request.")
    why_it_matters: str = Field(description="Impact on scope, cost, timeline, or delivery.")
    suggested_question: str = Field(
        description="Concise, non-technical question for the client."
    )
    priority: Priority = Field(default="medium")


class LLMClassificationOutput(BaseModel):
    project_title: str = Field(default="Project Request Brief")
    objective: str = Field(default="")
    requirements: list[LLMRequirement] = Field(default_factory=list)
    ambiguity_flags: list[LLMAmbiguityFlag] = Field(default_factory=list)
    unresolved_decisions: list[LLMUnresolvedDecision] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)


class LLMDecisionReviewOutput(BaseModel):
    """Focused second-pass output listing only material unresolved decisions."""

    unresolved_decisions: list[LLMUnresolvedDecision] = Field(default_factory=list)


def build_decision_review_schema() -> dict[str, Any]:
    """Strict, flat JSON schema for the domain-agnostic second-pass decision review."""
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "unresolved_decisions": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "decision": {"type": "string"},
                        "why_it_matters": {"type": "string"},
                        "suggested_question": {"type": "string"},
                        "priority": {
                            "type": "string",
                            "enum": ["high", "medium", "low"],
                        },
                    },
                    "required": [
                        "decision",
                        "why_it_matters",
                        "suggested_question",
                        "priority",
                    ],
                },
            }
        },
        "required": ["unresolved_decisions"],
    }


# ---------------------------------------------------------------------------
# PDF export payload (accepts edited brief/checklist/questions + original evidence)
# ---------------------------------------------------------------------------


class ClarificationResponseItem(BaseModel):
    decision_id: str = Field(min_length=1, max_length=MAX_PDF_DECISION_ID_CHARS)
    question: str = Field(max_length=MAX_PDF_QUESTION_CHARS)
    answer: str = Field(default="", max_length=MAX_PDF_ANSWER_CHARS)
    status: Literal["pending", "resolved"] = "pending"
    updated_at: str | None = Field(default=None, max_length=MAX_PDF_TIMESTAMP_CHARS)


class ExportPdfRequest(BaseModel):
    original_request: str = Field(min_length=1, max_length=settings.max_request_chars)
    brief: BriefDraft
    requirements: list[Requirement] = Field(
        default_factory=list, max_length=MAX_PDF_REQUIREMENTS
    )
    ambiguity_flags: list[AmbiguityFlag] = Field(
        default_factory=list, max_length=MAX_PDF_AMBIGUITY_FLAGS
    )
    unresolved_decisions: list[UnresolvedDecision] = Field(
        default_factory=list, max_length=MAX_PDF_UNRESOLVED_DECISIONS
    )
    deliverables_checklist: list[ChecklistItem] = Field(
        default_factory=list, max_length=MAX_PDF_CHECKLIST_ITEMS
    )
    completed_checklist_ids: list[str] = Field(
        default_factory=list, max_length=MAX_PDF_COMPLETED_CHECKLIST_IDS
    )
    client_questions: list[ClientQuestion] = Field(
        default_factory=list, max_length=MAX_PDF_CLIENT_QUESTIONS
    )
    acceptance_criteria: list[AcceptanceCriterion] = Field(
        default_factory=list, max_length=MAX_PDF_ACCEPTANCE_CRITERIA
    )
    clarification_responses: list[ClarificationResponseItem] = Field(
        default_factory=list, max_length=MAX_PDF_CLARIFICATIONS
    )
    analysis_note: str = Field(
        default="AI-generated draft. Review and confirm all details with the client.",
        max_length=MAX_PDF_NOTE_CHARS,
    )
    edited: bool = False

    @field_validator("original_request")
    @classmethod
    def check_original_request_limit(cls, value: str) -> str:
        if len(value) > settings.max_request_chars:
            raise ValueError(
                f"original_request exceeds the {settings.max_request_chars} character limit."
            )
        return value

    @model_validator(mode="after")
    def bound_nested_export_fields(self):
        if len(self.brief.project_title) > MAX_PDF_BRIEF_TITLE_CHARS:
            raise ValueError(
                f"brief.project_title exceeds {MAX_PDF_BRIEF_TITLE_CHARS} characters."
            )
        if len(self.brief.objective) > MAX_PDF_BRIEF_TEXT_CHARS:
            raise ValueError(
                f"brief.objective exceeds {MAX_PDF_BRIEF_TEXT_CHARS} characters."
            )
        if len(self.brief.scope_summary) > MAX_PDF_BRIEF_TEXT_CHARS:
            raise ValueError(
                f"brief.scope_summary exceeds {MAX_PDF_BRIEF_TEXT_CHARS} characters."
            )
        for field_name in ("confirmed_scope", "unresolved_fields", "assumptions"):
            items = getattr(self.brief, field_name)
            if len(items) > MAX_PDF_BRIEF_LIST_ITEMS:
                raise ValueError(
                    f"brief.{field_name} exceeds {MAX_PDF_BRIEF_LIST_ITEMS} items."
                )
            for item in items:
                if len(item) > MAX_PDF_BRIEF_ITEM_CHARS:
                    raise ValueError(
                        f"Items in brief.{field_name} must not exceed {MAX_PDF_BRIEF_ITEM_CHARS} characters."
                    )
        for cid in self.completed_checklist_ids:
            if len(cid) > MAX_PDF_CHECKLIST_ID_CHARS:
                raise ValueError(
                    f"completed_checklist_ids entries must not exceed {MAX_PDF_CHECKLIST_ID_CHARS} characters."
                )
        for req in self.requirements:
            if len(req.statement) > MAX_PDF_BRIEF_ITEM_CHARS or len(req.explanation) > MAX_PDF_BRIEF_ITEM_CHARS:
                raise ValueError("Requirement text exceeds maximum allowed length.")
            if req.evidence_quote and len(req.evidence_quote) > settings.max_request_chars:
                raise ValueError("Requirement evidence_quote exceeds maximum allowed length.")
            if req.client_question and len(req.client_question) > MAX_PDF_QUESTION_CHARS:
                raise ValueError("Requirement client_question exceeds maximum allowed length.")
        for flag in self.ambiguity_flags:
            if len(flag.evidence_quote) > settings.max_request_chars or len(flag.clarification_needed) > MAX_PDF_QUESTION_CHARS:
                raise ValueError("Ambiguity flag text exceeds maximum allowed length.")
        for dec in self.unresolved_decisions:
            if len(dec.decision) > MAX_PDF_BRIEF_ITEM_CHARS or len(dec.why_it_matters) > MAX_PDF_BRIEF_ITEM_CHARS or len(dec.suggested_question) > MAX_PDF_QUESTION_CHARS:
                raise ValueError("Unresolved decision text exceeds maximum allowed length.")
        for item in self.deliverables_checklist:
            if len(item.id) > MAX_PDF_CHECKLIST_ID_CHARS or len(item.item) > MAX_PDF_BRIEF_ITEM_CHARS or len(item.detail) > MAX_PDF_BRIEF_ITEM_CHARS:
                raise ValueError("Checklist item text exceeds maximum allowed length.")
        for q in self.client_questions:
            if len(q.question) > MAX_PDF_QUESTION_CHARS or len(q.reason) > MAX_PDF_BRIEF_ITEM_CHARS:
                raise ValueError("Client question text exceeds maximum allowed length.")
        req_by_id = {req.id: req for req in self.requirements}
        for ac in self.acceptance_criteria:
            if len(ac.criterion) > MAX_PDF_CRITERION_CHARS:
                raise ValueError("Acceptance criterion text exceeds maximum allowed length.")
            if ac.evidence_quote and len(ac.evidence_quote) > settings.max_request_chars:
                raise ValueError("Acceptance criterion evidence_quote exceeds maximum allowed length.")
            if ac.basis == "explicit":
                source_req = req_by_id.get(ac.source_requirement_id or "")
                if source_req is None:
                    raise ValueError(
                        f"Explicit acceptance criterion {ac.id} references unknown requirement "
                        f"{ac.source_requirement_id}."
                    )
                if source_req.status != "confirmed":
                    raise ValueError(
                        f"Explicit acceptance criterion {ac.id} must reference a confirmed requirement."
                    )
                if ac.evidence_quote not in self.original_request:
                    raise ValueError(
                        f"Evidence for acceptance criterion {ac.id} is not an exact source quotation."
                    )
            elif ac.source_requirement_id is not None and ac.source_requirement_id not in req_by_id:
                raise ValueError(
                    f"Suggested acceptance criterion {ac.id} references unknown requirement "
                    f"{ac.source_requirement_id}."
                )
        return self


def build_ollama_response_schema(
    evidence_ids: list[str],
    ambiguity_ids: list[str],
) -> dict[str, Any]:
    """
    Build a flat, $ref-free JSON schema tailored to the current request's exact IDs.

    Key reliability choices for small local models (e.g. Qwen3:1.7B via Ollama):
    - Every property is explicitly listed in `required` so fields cannot be omitted.
    - `additionalProperties: false` blocks invented keys.
    - `status` is ordered before `evidence_id` so the model commits to a classification
      before selecting an E# ID or null.
    - `evidence_id` is constrained to an exact `enum` of registered IDs (plus `null`
      for requirements so missing items can pass).
    """
    req_evidence_schema: dict[str, Any]
    if evidence_ids:
        req_evidence_schema = {
            "anyOf": [
                {"type": "string", "enum": evidence_ids},
                {"type": "null"},
            ]
        }
    else:
        req_evidence_schema = {"type": "null"}

    all_flag_ids = list(dict.fromkeys([*ambiguity_ids, *evidence_ids]))
    ambiguity_items_schema: dict[str, Any]
    if all_flag_ids:
        ambiguity_items_schema = {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "evidence_id": {"type": "string", "enum": all_flag_ids},
                    "term": {"type": "string"},
                    "why_unclear": {"type": "string"},
                    "clarification_needed": {"type": "string"},
                },
                "required": [
                    "evidence_id",
                    "term",
                    "why_unclear",
                    "clarification_needed",
                ],
            },
        }
    else:
        ambiguity_items_schema = {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {},
                "required": [],
                "additionalProperties": False,
            },
        }

    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "project_title": {"type": "string"},
            "objective": {"type": "string"},
            "requirements": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "status": {
                            "type": "string",
                            "enum": ["confirmed", "unclear", "missing"],
                        },
                        "evidence_id": req_evidence_schema,
                        "category": {
                            "type": "string",
                            "enum": list(ALLOWED_CATEGORIES),
                        },
                        "statement": {"type": "string"},
                        "explanation": {"type": "string"},
                        "client_question": {
                            "anyOf": [{"type": "string"}, {"type": "null"}]
                        },
                    },
                    "required": [
                        "status",
                        "evidence_id",
                        "category",
                        "statement",
                        "explanation",
                        "client_question",
                    ],
                },
            },
            "ambiguity_flags": ambiguity_items_schema,
            "unresolved_decisions": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "decision": {"type": "string"},
                        "why_it_matters": {"type": "string"},
                        "suggested_question": {"type": "string"},
                        "priority": {
                            "type": "string",
                            "enum": ["high", "medium", "low"],
                        },
                    },
                    "required": [
                        "decision",
                        "why_it_matters",
                        "suggested_question",
                        "priority",
                    ],
                },
            },
            "assumptions": {
                "type": "array",
                "items": {"type": "string"},
            },
        },
        "required": [
            "project_title",
            "objective",
            "requirements",
            "ambiguity_flags",
            "unresolved_decisions",
            "assumptions",
        ],
    }


def build_llm_response_schema(
    evidence_ids: list[str],
    ambiguity_ids: list[str],
) -> dict[str, Any]:
    """Provider-independent alias for the per-request strict JSON schema."""
    return build_ollama_response_schema(evidence_ids, ambiguity_ids)
