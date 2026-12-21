from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator


Status = Literal["confirmed", "unclear", "missing"]
Priority = Literal["high", "medium", "low"]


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
            if item.evidence_quote is not None and item.evidence_quote not in self.original_request:
                raise ValueError(
                    f"Evidence for {item.id} is not an exact source quotation."
                )
        for flag in self.ambiguity_flags:
            if not flag.evidence_quote.strip() or flag.evidence_quote not in self.original_request:
                raise ValueError(
                    f"Ambiguity evidence for {flag.term} is not an exact source quotation."
                )
        return self


# ---------------------------------------------------------------------------
# Compact LLM intermediate models (reference Python-extracted evidence IDs)
# ---------------------------------------------------------------------------


class LLMRequirement(BaseModel):
    evidence_id: str | None = Field(
        default=None,
        description="Exact span ID from the extracted evidence list (e.g. 'E1'). Must be null when status is 'missing'.",
    )
    category: str = Field(
        default="Functional",
        description="Short category such as Functional, Non-Functional, Design, Integration, Timeline, Scope, or Delivery.",
    )
    statement: str = Field(description="Clear, concise requirement statement.")
    status: Status = Field(description="confirmed, unclear, or missing.")
    explanation: str = Field(description="Brief reason for this classification.")
    client_question: str | None = Field(
        default=None,
        description="Question to ask the client if unclear or missing; null if confirmed.",
    )


class LLMAmbiguityFlag(BaseModel):
    evidence_id: str | None = Field(
        default=None,
        description="ID of the extracted evidence or ambiguity span (e.g. 'A1' or 'E1').",
    )
    term: str = Field(description="The vague or subjective word/phrase.")
    why_unclear: str = Field(description="Why this wording needs clarification.")
    clarification_needed: str = Field(description="Specific question or criteria needed.")


class LLMUnresolvedDecision(BaseModel):
    decision: str = Field(description="Decision that is not settled in the request.")
    why_it_matters: str = Field(description="Impact on scope, cost, timeline, or delivery.")
    suggested_question: str = Field(description="Concise question for the client.")
    priority: Priority = Field(default="medium")


class LLMClassificationOutput(BaseModel):
    project_title: str = Field(default="Project Request Brief")
    objective: str = Field(default="")
    requirements: list[LLMRequirement] = Field(default_factory=list)
    ambiguity_flags: list[LLMAmbiguityFlag] = Field(default_factory=list)
    unresolved_decisions: list[LLMUnresolvedDecision] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
