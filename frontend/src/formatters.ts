import type {
  AcceptanceCriterion,
  AnalysisResponse,
  BriefDraft,
  ChecklistItem,
  ClientQuestion,
} from "./types";
import type { ClarificationDecisionItem } from "./clarifications";

function normalizeText(value: string): string {
  return value.trim().replace(/\s+/g, " ").toLowerCase();
}

export interface QuestionContext {
  label: string;
  quote?: string;
}

/**
 * Derive source evidence / ambiguity context for a client question directly
 * from the verified AnalysisResponse without mutating backend contracts.
 */
export function findQuestionContext(
  question: ClientQuestion,
  result: AnalysisResponse
): QuestionContext | null {
  const key = normalizeText(question.question);

  const matchingFlag = result.ambiguity_flags.find(
    (flag) => normalizeText(flag.clarification_needed) === key
  );
  if (matchingFlag) {
    return {
      label: `Ambiguous term: “${matchingFlag.term}”`,
      quote: matchingFlag.evidence_quote,
    };
  }

  const matchingReq = result.requirements.find(
    (req) => req.client_question && normalizeText(req.client_question) === key
  );
  if (matchingReq) {
    return {
      label: `${matchingReq.id} · ${matchingReq.status}`,
      quote: matchingReq.evidence_quote ?? undefined,
    };
  }

  const matchingDecision = result.unresolved_decisions.find(
    (dec) => normalizeText(dec.suggested_question) === key
  );
  if (matchingDecision) {
    return {
      label: `Missing decision: ${matchingDecision.decision}`,
    };
  }

  return null;
}

export function isBriefModified(
  current: Readonly<BriefDraft>,
  original: Readonly<BriefDraft>
): boolean {
  const arraysEqual = (a: readonly string[], b: readonly string[]) =>
    a.length === b.length && a.every((val, i) => val === b[i]);

  return (
    current.project_title !== original.project_title ||
    current.objective !== original.objective ||
    current.scope_summary !== original.scope_summary ||
    !arraysEqual(current.confirmed_scope, original.confirmed_scope) ||
    !arraysEqual(current.unresolved_fields, original.unresolved_fields) ||
    !arraysEqual(current.assumptions, original.assumptions)
  );
}

/**
 * Human-readable specification clarity label for a checklist item.
 * Keeps underlying wire enum values ("ready" | "to_confirm") backward-compatible.
 */
export function formatChecklistSpecStatus(
  status: ChecklistItem["status"]
): "Confirmed scope" | "Needs confirmation" {
  return status === "ready" ? "Confirmed scope" : "Needs confirmation";
}

/**
 * Human-readable deliverable completion label independent of requirement clarity.
 * Returns "Status unavailable" when completion state is not supplied.
 */
export function formatChecklistCompletion(
  completedIds: Record<string, boolean> | null | undefined,
  itemId: string
): "Completed" | "Not started" | "Status unavailable" {
  if (!completedIds) {
    return "Status unavailable";
  }
  return completedIds[itemId] ? "Completed" : "Not started";
}

/**
 * Format checklist items using standard Markdown `[x]` / `[ ]` syntax with
 * clearly separated specification status and completion progress labels.
 */
export function formatChecklistMarkdown(
  checklist: ChecklistItem[],
  completedIds?: Record<string, boolean> | null
): string {
  if (!checklist.length) {
    return "- (No deliverables generated)";
  }
  return checklist
    .map((item) => {
      const box = completedIds?.[item.id] ? "x" : " ";
      const specLabel = formatChecklistSpecStatus(item.status);
      const completionLabel = formatChecklistCompletion(completedIds, item.id);
      const ref = item.source_requirement_id
        ? ` [${item.source_requirement_id}]`
        : "";
      return `- [${box}] ${item.item}${ref} (${specLabel} · ${completionLabel}) — ${item.detail}`;
    })
    .join("\n");
}

export function formatQuestionsMarkdown(
  questions: ClientQuestion[],
  result?: AnalysisResponse | null
): string {
  if (!questions.length) {
    return "No clarification questions generated.";
  }
  return questions
    .map((q, idx) => {
      const ctx = result ? findQuestionContext(q, result) : null;
      const contextNote = ctx?.quote ? `\n   Evidence: "${ctx.quote}"` : "";
      return `${idx + 1}. [${q.priority.toUpperCase()}] ${q.question}\n   Reason: ${q.reason}${contextNote}`;
    })
    .join("\n\n");
}

export function formatClarificationsMarkdown(
  clarifications: ClarificationDecisionItem[]
): string {
  if (!clarifications.length) {
    return "No unresolved decisions recorded.";
  }
  return clarifications
    .map((item) => {
      const statusTag =
        item.record.status === "resolved" ? "RESOLVED" : "PENDING";
      const answerText = item.record.answer.trim()
        ? item.record.answer.trim()
        : "_No client answer recorded yet._";
      const updated = item.record.updatedAt
        ? `\n  - Updated: ${item.record.updatedAt}`
        : "";
      return `- **[${statusTag}]** ${item.suggestedQuestion} (\`${item.decisionId}\`)\n  - Decision: ${item.decision}\n  - Client answer: ${answerText}${updated}`;
    })
    .join("\n\n");
}

export function formatAcceptanceCriteriaMarkdown(
  criteria?: AcceptanceCriterion[] | null
): string[] {
  if (!criteria || !criteria.length) {
    return [];
  }

  const explicit = criteria.filter((item) => item.basis === "explicit");
  const suggested = criteria.filter((item) => item.basis === "suggested");
  const lines: string[] = [];

  if (explicit.length) {
    lines.push("", "## Evidence-Supported Acceptance Criteria");
    for (const item of explicit) {
      const ref = item.source_requirement_id
        ? ` [${item.source_requirement_id}]`
        : "";
      const quote = item.evidence_quote
        ? `\n  - Evidence: "${item.evidence_quote}"`
        : "";
      lines.push(
        `- **${item.id}**${ref} (Explicitly supported): ${item.criterion}${quote}`
      );
    }
  }

  if (suggested.length) {
    lines.push(
      "",
      "## Suggested Acceptance Criteria (Requires Client Confirmation)",
      "_Proposals only — these items are not approved commitments or confirmed scope._",
      ""
    );
    for (const item of suggested) {
      lines.push(
        `- **${item.id}** (Suggested — requires client confirmation): ${item.criterion}`
      );
    }
  }

  return lines;
}

export function formatFullBriefMarkdown(
  brief: BriefDraft,
  checklist: ChecklistItem[],
  completedIds: Record<string, boolean>,
  questions: ClientQuestion[],
  result: AnalysisResponse,
  edited: boolean,
  clarifications: ClarificationDecisionItem[] = []
): string {
  const acceptanceCriteriaLines = formatAcceptanceCriteriaMarkdown(
    result.acceptance_criteria
  );
  const clarificationSection = clarifications.length
    ? [
        "",
        "## Client Clarification Responses",
        "_Client-provided answers are recorded separately and do not modify original AI-generated requirements or evidence quotes._",
        "",
        formatClarificationsMarkdown(clarifications),
      ]
    : [];

  const sections: string[] = [
    `# Project Brief: ${brief.project_title || "Untitled Project"}`,
    edited
      ? "_Status: AI-generated draft (edited by user)_"
      : "_Status: AI-generated draft (unedited)_",
    "",
    "## Objective",
    brief.objective || "_Not specified_",
    "",
    "## Confirmed Scope",
    ...(brief.confirmed_scope.length
      ? brief.confirmed_scope.map((item) => `- ${item}`)
      : ["- None confirmed yet."]),
    "",
    "## Scope Summary",
    brief.scope_summary || "_Not specified_",
    "",
    "## To Be Confirmed",
    ...(brief.unresolved_fields.length
      ? brief.unresolved_fields.map((item) => `- ${item}`)
      : ["- None"]),
    "",
    "## Assumptions",
    ...(brief.assumptions.length
      ? brief.assumptions.map((item) => `- ${item}`)
      : ["- None recorded."]),
    "",
    "## Deliverables Checklist",
    formatChecklistMarkdown(checklist, completedIds),
    ...acceptanceCriteriaLines,
    "",
    "## Client Questions",
    formatQuestionsMarkdown(questions, result),
    ...clarificationSection,
    "",
    "## Original Request (Preserved)",
    result.original_request,
    "",
    `> ${result.analysis_note}`,
  ];

  return sections.join("\n");
}
