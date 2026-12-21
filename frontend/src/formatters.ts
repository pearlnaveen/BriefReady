import type {
  AnalysisResponse,
  BriefDraft,
  ChecklistItem,
  ClientQuestion,
} from "./types";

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
  current: BriefDraft,
  original: BriefDraft
): boolean {
  const arraysEqual = (a: string[], b: string[]) =>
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
 * Format checklist items using standard Markdown `[x]` / `[ ]` syntax.
 */
export function formatChecklistMarkdown(
  checklist: ChecklistItem[],
  completedIds: Record<string, boolean>
): string {
  if (!checklist.length) {
    return "- (No deliverables generated)";
  }
  return checklist
    .map((item) => {
      const box = completedIds[item.id] ? "x" : " ";
      const statusTag = item.status === "to_confirm" ? " (To confirm)" : "";
      const ref = item.source_requirement_id
        ? ` [${item.source_requirement_id}]`
        : "";
      return `- [${box}] ${item.item}${statusTag}${ref} — ${item.detail}`;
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

export function formatFullBriefMarkdown(
  brief: BriefDraft,
  checklist: ChecklistItem[],
  completedIds: Record<string, boolean>,
  questions: ClientQuestion[],
  result: AnalysisResponse,
  edited: boolean
): string {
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
    "",
    "## Client Questions",
    formatQuestionsMarkdown(questions, result),
    "",
    "## Original Request (Preserved)",
    result.original_request,
    "",
    `> ${result.analysis_note}`,
  ];

  return sections.join("\n");
}
