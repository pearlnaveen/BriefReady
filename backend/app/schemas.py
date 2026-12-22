from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator


Status = Literal["confirmed", "unclear", "missing"]
Priority = Literal["high", "medium", "low"]
SCHEMA_VERSION = "strict-enum-v2"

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
    request_text: str = Field(min_length=12, max_length=12000)

    @field_validator("request_text")
    @classmethod
    def strip_request(cls, value: str) -> str:
        value = value.strip()

        if len(value) < 12:
            raise ValueError(
                "Please paste a project request containing at least 12 characters."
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


class AnalysisResponse(BaseModel):
    original_request: str
    requirements: list[Requirement]
    ambiguity_flags: list[AmbiguityFlag]
    unresolved_decisions: list[UnresolvedDecision]
    brief: BriefDraft
    deliverables_checklist: list[ChecklistItem]
    client_questions: list[ClientQuestion]
    analysis_note: str = (
        "AI-generated draft. Review and confirm all details with the client."
    )

    @model_validator(mode="after")
    def verify_quotes(self):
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


class ExportPdfRequest(BaseModel):
    original_request: str = Field(min_length=1, max_length=12000)
    brief: BriefDraft
    requirements: list[Requirement] = Field(default_factory=list)
    ambiguity_flags: list[AmbiguityFlag] = Field(default_factory=list)
    unresolved_decisions: list[UnresolvedDecision] = Field(default_factory=list)
    deliverables_checklist: list[ChecklistItem] = Field(default_factory=list)
    completed_checklist_ids: list[str] = Field(default_factory=list)
    client_questions: list[ClientQuestion] = Field(default_factory=list)
    analysis_note: str = (
        "AI-generated draft. Review and confirm all details with the client."
    )
    edited: bool = False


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
