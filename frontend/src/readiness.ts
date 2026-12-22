import type { AnalysisResponse, Priority, Status } from "./types";
import type { ClarificationRecords } from "./clarifications";
import { buildDecisionItems } from "./clarifications.ts";

export type ReadinessStatus = "READY" | "NEEDS_CLARIFICATION" | "INCOMPLETE";

export type RecommendationSource =
  | "validation"
  | "missing"
  | "decision"
  | "unclear"
  | "ambiguity"
  | "question";

export interface ReadinessCounts {
  confirmed: number;
  unclear: number;
  missing: number;
  unresolvedDecisions: number;
  resolvedDecisions: number;
  totalDecisions: number;
  ambiguityFlags: number;
  clientQuestions: number;
  openQuestions: number;
}

export interface ReadinessRecommendation {
  id: string;
  source: RecommendationSource;
  sourceLabel: string;
  priority: Priority;
  text: string;
  sourceRequirementId?: string;
}

export interface ProjectReadiness {
  hasAnalysis: boolean;
  status: ReadinessStatus;
  label: string;
  summary: string;
  counts: ReadinessCounts;
  recommendations: ReadinessRecommendation[];
  invalidIssues: string[];
}

const VALID_STATUSES = new Set<Status>(["confirmed", "unclear", "missing"]);
const VALID_PRIORITIES = new Set<Priority>(["high", "medium", "low"]);

const PRIORITY_RANK: Record<Priority, number> = {
  high: 0,
  medium: 1,
  low: 2,
};

const SOURCE_RANK: Record<RecommendationSource, number> = {
  validation: 0,
  missing: 1,
  decision: 2,
  unclear: 3,
  ambiguity: 4,
  question: 5,
};

const EMPTY_COUNTS: ReadinessCounts = {
  confirmed: 0,
  unclear: 0,
  missing: 0,
  unresolvedDecisions: 0,
  resolvedDecisions: 0,
  totalDecisions: 0,
  ambiguityFlags: 0,
  clientQuestions: 0,
  openQuestions: 0,
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function asNonEmptyString(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  return trimmed.length > 0 ? trimmed : null;
}

function normalizePriority(value: unknown, fallback: Priority): Priority {
  if (typeof value === "string" && VALID_PRIORITIES.has(value as Priority)) {
    return value as Priority;
  }
  return fallback;
}

function normalizeDedupeKey(text: string): string {
  return text
    .trim()
    .replace(/\s+/g, " ")
    .replace(/[.?!]+$/, "")
    .toLowerCase();
}

function pluralize(count: number, singular: string, plural?: string): string {
  return `${count} ${count === 1 ? singular : plural ?? `${singular}s`}`;
}

function buildClarificationSummary(counts: ReadinessCounts): string {
  const parts: string[] = [];
  if (counts.unclear > 0) {
    parts.push(pluralize(counts.unclear, "unclear requirement"));
  }
  if (counts.unresolvedDecisions > 0) {
    parts.push(pluralize(counts.unresolvedDecisions, "unresolved decision"));
  }
  if (counts.ambiguityFlags > 0) {
    parts.push(pluralize(counts.ambiguityFlags, "vague term"));
  }
  if (counts.openQuestions > 0 && parts.length === 0) {
    parts.push(pluralize(counts.openQuestions, "open client question"));
  }

  const joined =
    parts.length <= 1
      ? parts[0] ?? "open questions"
      : parts.length === 2
      ? `${parts[0]} and ${parts[1]}`
      : `${parts.slice(0, -1).join(", ")}, and ${parts[parts.length - 1]}`;

  return `Clarify ${joined} before committing to development scope.`;
}

function pushUniqueRecommendation(
  target: ReadinessRecommendation[],
  seen: Set<string>,
  item: ReadinessRecommendation
): void {
  const key = normalizeDedupeKey(item.text);
  if (!key || seen.has(key)) return;
  seen.add(key);
  target.push(item);
}

/**
 * Deterministically evaluate whether an AnalysisResponse contains enough
 * verified, unambiguous information to begin development.
 *
 * Rules (strict priority order):
 * 1. INCOMPLETE: null/malformed response, missing required arrays, blank
 *    original request, zero extracted or zero confirmed requirements,
 *    invalid requirement records or missing/non-verbatim evidence quotes on
 *    confirmed/unclear items, or one or more missing requirements.
 * 2. NEEDS_CLARIFICATION: structurally valid with >= 1 confirmed requirement
 *    and zero missing requirements, but has >= 1 unclear requirement,
 *    unresolved decision, ambiguity flag, or open client question.
 * 3. READY: structurally valid, >= 1 confirmed requirement, and zero missing,
 *    unclear, unresolved decision, ambiguity flag, or client question items.
 */
export function evaluateProjectReadiness(
  analysis: AnalysisResponse | null | undefined,
  clarificationRecords: ClarificationRecords = {}
): ProjectReadiness {
  if (analysis === null || analysis === undefined) {
    return {
      hasAnalysis: false,
      status: "INCOMPLETE",
      label: "Incomplete",
      summary: "Submit a project request to evaluate readiness.",
      counts: { ...EMPTY_COUNTS },
      recommendations: [],
      invalidIssues: [],
    };
  }

  const invalidIssues: string[] = [];
  const recommendations: ReadinessRecommendation[] = [];
  const seenRecommendations = new Set<string>();

  if (!isRecord(analysis)) {
    invalidIssues.push("Analysis response is malformed or unreadable.");
    return {
      hasAnalysis: true,
      status: "INCOMPLETE",
      label: "Incomplete",
      summary:
        "The analysis result is incomplete or invalid and cannot be relied on yet.",
      counts: { ...EMPTY_COUNTS },
      recommendations: [
        {
          id: "rec-val-0",
          source: "validation",
          sourceLabel: "Validation",
          priority: "high",
          text: invalidIssues[0],
        },
      ],
      invalidIssues,
    };
  }

  const originalRequest = asNonEmptyString(analysis.original_request);
  if (!originalRequest) {
    invalidIssues.push("Original project request text is missing.");
  }

  const rawRequirements = Array.isArray(analysis.requirements)
    ? analysis.requirements
    : null;
  const rawAmbiguities = Array.isArray(analysis.ambiguity_flags)
    ? analysis.ambiguity_flags
    : null;
  const rawDecisions = Array.isArray(analysis.unresolved_decisions)
    ? analysis.unresolved_decisions
    : null;
  const rawQuestions = Array.isArray(analysis.client_questions)
    ? analysis.client_questions
    : null;

  if (!rawRequirements) {
    invalidIssues.push("Requirements list is missing from the analysis result.");
  }
  if (!rawAmbiguities) {
    invalidIssues.push("Ambiguity flags list is missing from the analysis result.");
  }
  if (!rawDecisions) {
    invalidIssues.push(
      "Unresolved decisions list is missing from the analysis result."
    );
  }
  if (!rawQuestions) {
    invalidIssues.push(
      "Client questions list is missing from the analysis result."
    );
  }

  const counts: ReadinessCounts = { ...EMPTY_COUNTS };

  const resolvedDecisionQuestionKeys = new Set<string>();
  const unresolvedSourceQuestionKeys = new Set<string>();

  if (rawRequirements) {
    rawRequirements.forEach((entry, index) => {
      if (!isRecord(entry)) {
        invalidIssues.push(`Requirement entry #${index + 1} is malformed.`);
        return;
      }

      const reqId = asNonEmptyString(entry.id) ?? `REQ-${index + 1}`;
      const status = entry.status;
      const statement = asNonEmptyString(entry.statement);
      const quote = asNonEmptyString(entry.evidence_quote);
      const question = asNonEmptyString(entry.client_question);

      if (typeof status !== "string" || !VALID_STATUSES.has(status as Status)) {
        invalidIssues.push(`Requirement ${reqId} has an invalid status.`);
        return;
      }

      if (!statement) {
        invalidIssues.push(`Requirement ${reqId} is missing a statement.`);
      }

      if (status === "confirmed") {
        counts.confirmed += 1;
        if (!quote) {
          invalidIssues.push(
            `Confirmed requirement ${reqId} is missing an exact source quote.`
          );
        } else if (originalRequest && !originalRequest.includes(quote)) {
          invalidIssues.push(
            `Confirmed requirement ${reqId} quotes text not found in the original request.`
          );
        }
      } else if (status === "unclear") {
        counts.unclear += 1;
        if (!quote) {
          invalidIssues.push(
            `Unclear requirement ${reqId} is missing an exact source quote.`
          );
        } else if (originalRequest && !originalRequest.includes(quote)) {
          invalidIssues.push(
            `Unclear requirement ${reqId} quotes text not found in the original request.`
          );
        }
        const actionText = question ?? statement;
        if (question) {
          unresolvedSourceQuestionKeys.add(normalizeDedupeKey(question));
        }
        if (actionText) {
          pushUniqueRecommendation(recommendations, seenRecommendations, {
            id: `rec-unclear-${reqId}`,
            source: "unclear",
            sourceLabel: "Unclear",
            priority: "medium",
            text: actionText,
            sourceRequirementId: asNonEmptyString(entry.id) ?? undefined,
          });
        }
      } else if (status === "missing") {
        counts.missing += 1;
        const actionText = question ?? statement;
        if (question) {
          unresolvedSourceQuestionKeys.add(normalizeDedupeKey(question));
        }
        if (actionText) {
          pushUniqueRecommendation(recommendations, seenRecommendations, {
            id: `rec-missing-${reqId}`,
            source: "missing",
            sourceLabel: "Missing",
            priority: "high",
            text: actionText,
            sourceRequirementId: asNonEmptyString(entry.id) ?? undefined,
          });
        }
      }
    });
  }

  if (rawRequirements && rawRequirements.length === 0) {
    invalidIssues.push("No requirements were extracted from the project request.");
  } else if (rawRequirements && counts.confirmed === 0) {
    invalidIssues.push(
      "No confirmed requirements were identified to anchor project scope."
    );
  }

  if (rawDecisions) {
    rawDecisions.forEach((entry, index) => {
      if (!isRecord(entry)) {
        invalidIssues.push(`Unresolved decision #${index + 1} is malformed.`);
      }
    });

    const decisionItems = buildDecisionItems(analysis, clarificationRecords);
    counts.totalDecisions = decisionItems.length;

    decisionItems.forEach((item, index) => {
      const isClientResolved =
        item.record.status === "resolved" &&
        item.record.answer.trim().length > 0;
      const questionKey = item.suggestedQuestion
        ? normalizeDedupeKey(item.suggestedQuestion)
        : "";

      if (isClientResolved) {
        counts.resolvedDecisions += 1;
        if (questionKey) {
          resolvedDecisionQuestionKeys.add(questionKey);
        }
        return;
      }

      counts.unresolvedDecisions += 1;
      if (questionKey) {
        unresolvedSourceQuestionKeys.add(questionKey);
      }
      const actionText = item.suggestedQuestion || item.decision;
      if (actionText) {
        pushUniqueRecommendation(recommendations, seenRecommendations, {
          id: `rec-decision-${item.decisionId || index}`,
          source: "decision",
          sourceLabel: "Decision",
          priority: normalizePriority(item.priority, "medium"),
          text: actionText,
        });
      }
    });
  }

  if (rawAmbiguities) {
    rawAmbiguities.forEach((entry, index) => {
      if (!isRecord(entry)) {
        invalidIssues.push(`Ambiguity flag #${index + 1} is malformed.`);
        return;
      }
      counts.ambiguityFlags += 1;
      const term = asNonEmptyString(entry.term);
      const clarification = asNonEmptyString(entry.clarification_needed);
      if (clarification) {
        unresolvedSourceQuestionKeys.add(normalizeDedupeKey(clarification));
      }
      const actionText = clarification ?? (term ? `Clarify "${term}".` : null);
      if (actionText) {
        pushUniqueRecommendation(recommendations, seenRecommendations, {
          id: `rec-ambiguity-${index}`,
          source: "ambiguity",
          sourceLabel: "Vague wording",
          priority: "medium",
          text: actionText,
        });
      }
    });
  }

  if (rawQuestions) {
    rawQuestions.forEach((entry, index) => {
      if (!isRecord(entry)) {
        invalidIssues.push(`Client question #${index + 1} is malformed.`);
        return;
      }
      counts.clientQuestions += 1;
      const qId = asNonEmptyString(entry.id) ?? `Q-${index + 1}`;
      const questionText = asNonEmptyString(entry.question);
      const qKey = questionText ? normalizeDedupeKey(questionText) : "";

      // A question is only considered addressed when it matches a client-resolved
      // decision AND is not also tied to an open requirement or ambiguity flag.
      const addressedByDecision =
        Boolean(qKey) &&
        resolvedDecisionQuestionKeys.has(qKey) &&
        !unresolvedSourceQuestionKeys.has(qKey);

      if (!addressedByDecision) {
        counts.openQuestions += 1;
        if (questionText) {
          pushUniqueRecommendation(recommendations, seenRecommendations, {
            id: `rec-question-${qId}`,
            source: "question",
            sourceLabel: "Question",
            priority: normalizePriority(entry.priority, "medium"),
            text: questionText,
          });
        }
      }
    });
  }

  invalidIssues.forEach((issue, index) => {
    pushUniqueRecommendation(recommendations, seenRecommendations, {
      id: `rec-val-${index}`,
      source: "validation",
      sourceLabel: "Validation",
      priority: "high",
      text: issue,
    });
  });

  recommendations.sort((a, b) => {
    const priorityDiff = PRIORITY_RANK[a.priority] - PRIORITY_RANK[b.priority];
    if (priorityDiff !== 0) return priorityDiff;
    return SOURCE_RANK[a.source] - SOURCE_RANK[b.source];
  });

  if (invalidIssues.length > 0) {
    return {
      hasAnalysis: true,
      status: "INCOMPLETE",
      label: "Incomplete",
      summary:
        "The analysis result is incomplete or failed integrity checks. Re-run analysis or supply a more specific request.",
      counts,
      recommendations,
      invalidIssues,
    };
  }

  if (counts.missing > 0) {
    return {
      hasAnalysis: true,
      status: "INCOMPLETE",
      label: "Incomplete",
      summary: `${pluralize(
        counts.missing,
        "missing requirement"
      )} must be defined before development can proceed.`,
      counts,
      recommendations,
      invalidIssues,
    };
  }

  if (
    counts.unclear > 0 ||
    counts.unresolvedDecisions > 0 ||
    counts.ambiguityFlags > 0 ||
    counts.openQuestions > 0
  ) {
    return {
      hasAnalysis: true,
      status: "NEEDS_CLARIFICATION",
      label: "Needs Clarification",
      summary: buildClarificationSummary(counts),
      counts,
      recommendations,
      invalidIssues,
    };
  }

  return {
    hasAnalysis: true,
    status: "READY",
    label: "Ready",
    summary:
      "All extracted requirements are confirmed with exact evidence and no unresolved decisions remain.",
    counts,
    recommendations: [],
    invalidIssues,
  };
}
