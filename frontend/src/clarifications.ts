import type { AnalysisResponse, Priority } from "./types";

export type ClarificationStatus = "pending" | "resolved";

export interface ClarificationRecord {
  decisionId: string;
  question: string;
  answer: string;
  status: ClarificationStatus;
  updatedAt: string;
}

export type ClarificationRecords = Record<string, ClarificationRecord>;

export interface ClarificationDecisionItem {
  decisionId: string;
  decision: string;
  whyItMatters: string;
  suggestedQuestion: string;
  priority: Priority;
  record: ClarificationRecord;
}

export interface ClarificationCounts {
  total: number;
  resolved: number;
  pending: number;
}

export interface ClarificationMutationResult {
  ok: boolean;
  error?: string;
  records: ClarificationRecords;
}

export interface StorageLike {
  getItem: (key: string) => string | null;
  setItem: (key: string, value: string) => void;
  removeItem?: (key: string) => void;
}

export const CLARIFICATIONS_STORAGE_KEY = "briefready-clarifications-v1";
const STORE_VERSION = 1;
const MAX_STORED_ANALYSES = 20;

interface PersistedClarificationStore {
  version: typeof STORE_VERSION;
  byAnalysis: Record<string, ClarificationRecords>;
}

function normalizeText(value: string): string {
  return value.trim().replace(/\s+/g, " ").toLowerCase();
}

/**
 * Deterministic 32-bit FNV-1a hash encoded as 8 lowercase hex characters.
 * Pure JS, zero dependencies, stable across browser reloads and Node.
 */
function fnv1aHex(input: string): string {
  let hash = 0x811c9dc5;
  for (let i = 0; i < input.length; i++) {
    hash ^= input.charCodeAt(i);
    hash = Math.imul(hash, 0x01000193);
  }
  return (hash >>> 0).toString(16).padStart(8, "0");
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function getDefaultStorage(): StorageLike | null {
  try {
    if (typeof window !== "undefined" && window.localStorage) {
      return window.localStorage;
    }
  } catch {
    return null;
  }
  return null;
}

/**
 * Compute a stable key scoping saved clarifications to a specific project request
 * without storing raw client request text as the storage key.
 */
export function computeAnalysisKey(originalRequest: string): string {
  return `req-${fnv1aHex(normalizeText(originalRequest))}`;
}

/**
 * Compute a deterministic ID for an unresolved decision. Uses an explicit `id`
 * when present in the payload, otherwise derives one from normalized content.
 */
export function computeDecisionId(
  decision: string,
  suggestedQuestion: string,
  explicitId?: string | null,
  occurrenceIndex = 0
): string {
  const cleanedExplicit =
    typeof explicitId === "string" ? explicitId.trim() : "";
  const base = cleanedExplicit
    ? cleanedExplicit
    : `dec-${fnv1aHex(
        `${normalizeText(decision)}|${normalizeText(suggestedQuestion)}`
      )}`;
  return occurrenceIndex > 0 ? `${base}-${occurrenceIndex}` : base;
}

export function createEmptyRecord(
  decisionId: string,
  question: string
): ClarificationRecord {
  return {
    decisionId,
    question,
    answer: "",
    status: "pending",
    updatedAt: "",
  };
}

/**
 * Build display-ready clarification items from an immutable AnalysisResponse
 * merged with independently stored client ClarificationRecords.
 */
export function buildDecisionItems(
  analysis: AnalysisResponse | null | undefined,
  records: ClarificationRecords = {}
): ClarificationDecisionItem[] {
  if (!analysis || !Array.isArray(analysis.unresolved_decisions)) {
    return [];
  }

  const seenCounts = new Map<string, number>();

  return analysis.unresolved_decisions.flatMap((entry) => {
    if (!isRecord(entry)) return [];

    const decision =
      typeof entry.decision === "string" ? entry.decision.trim() : "";
    const whyItMatters =
      typeof entry.why_it_matters === "string"
        ? entry.why_it_matters.trim()
        : "";
    const suggestedQuestion =
      typeof entry.suggested_question === "string"
        ? entry.suggested_question.trim()
        : "";
    const priority: Priority =
      entry.priority === "high" ||
      entry.priority === "medium" ||
      entry.priority === "low"
        ? entry.priority
        : "medium";
    const explicitId =
      typeof (entry as { id?: unknown }).id === "string"
        ? ((entry as { id?: string }).id ?? null)
        : null;

    const baseId = computeDecisionId(decision, suggestedQuestion, explicitId);
    const count = seenCounts.get(baseId) ?? 0;
    seenCounts.set(baseId, count + 1);
    const decisionId = computeDecisionId(
      decision,
      suggestedQuestion,
      explicitId,
      count
    );

    const existing = records[decisionId];
    const safeRecord: ClarificationRecord =
      existing && isValidClarificationRecord(existing)
        ? {
            decisionId,
            question: existing.question || suggestedQuestion,
            answer: existing.answer,
            // Never surface a resolved state without a non-empty client answer.
            status:
              existing.status === "resolved" && existing.answer.trim().length > 0
                ? "resolved"
                : "pending",
            updatedAt: existing.updatedAt,
          }
        : createEmptyRecord(decisionId, suggestedQuestion);

    return [
      {
        decisionId,
        decision: decision || "Unspecified decision",
        whyItMatters,
        suggestedQuestion,
        priority,
        record: safeRecord,
      },
    ];
  });
}

export function getClarificationCounts(
  items: ClarificationDecisionItem[]
): ClarificationCounts {
  const total = items.length;
  const resolved = items.filter(
    (item) =>
      item.record.status === "resolved" && item.record.answer.trim().length > 0
  ).length;
  return {
    total,
    resolved,
    pending: total - resolved,
  };
}

export function saveClarificationAnswer(
  records: ClarificationRecords,
  decisionId: string,
  question: string,
  answer: string,
  now = new Date().toISOString()
): ClarificationMutationResult {
  const trimmed = answer.trim();
  if (!trimmed) {
    return {
      ok: false,
      error: "Enter a client answer before saving.",
      records,
    };
  }

  const prev = records[decisionId];
  const nextStatus: ClarificationStatus =
    prev?.status === "resolved" ? "resolved" : "pending";

  return {
    ok: true,
    records: {
      ...records,
      [decisionId]: {
        decisionId,
        question,
        answer: trimmed,
        status: nextStatus,
        updatedAt: now,
      },
    },
  };
}

export function resolveClarificationDecision(
  records: ClarificationRecords,
  decisionId: string,
  question: string,
  answer: string,
  now = new Date().toISOString()
): ClarificationMutationResult {
  const trimmed = answer.trim();
  if (!trimmed) {
    return {
      ok: false,
      error: "A client answer is required to mark this decision resolved.",
      records,
    };
  }

  return {
    ok: true,
    records: {
      ...records,
      [decisionId]: {
        decisionId,
        question,
        answer: trimmed,
        status: "resolved",
        updatedAt: now,
      },
    },
  };
}

export function reopenClarificationDecision(
  records: ClarificationRecords,
  decisionId: string,
  question: string,
  now = new Date().toISOString()
): ClarificationRecords {
  const prev = records[decisionId];
  return {
    ...records,
    [decisionId]: {
      decisionId,
      question: prev?.question || question,
      answer: prev?.answer ?? "",
      status: "pending",
      updatedAt: now,
    },
  };
}

export function clearClarificationAnswer(
  records: ClarificationRecords,
  decisionId: string,
  question: string,
  now = new Date().toISOString()
): ClarificationRecords {
  return {
    ...records,
    [decisionId]: {
      decisionId,
      question,
      answer: "",
      status: "pending",
      updatedAt: now,
    },
  };
}

export function isValidClarificationRecord(
  value: unknown
): value is ClarificationRecord {
  if (!isRecord(value)) return false;
  if (typeof value.decisionId !== "string" || !value.decisionId.trim()) {
    return false;
  }
  if (typeof value.question !== "string") return false;
  if (typeof value.answer !== "string") return false;
  if (value.status !== "pending" && value.status !== "resolved") return false;
  if (typeof value.updatedAt !== "string") return false;
  return true;
}

function sanitizeRecordsMap(raw: unknown): ClarificationRecords {
  if (!isRecord(raw)) return {};
  const cleaned: ClarificationRecords = {};
  for (const [key, value] of Object.entries(raw)) {
    if (!isValidClarificationRecord(value)) continue;
    const safeStatus: ClarificationStatus =
      value.status === "resolved" && value.answer.trim().length > 0
        ? "resolved"
        : "pending";
    cleaned[key] = {
      decisionId: key,
      question: value.question,
      answer: value.answer,
      status: safeStatus,
      updatedAt: value.updatedAt,
    };
  }
  return cleaned;
}

function readStore(storage: StorageLike | null): PersistedClarificationStore {
  if (!storage) {
    return { version: STORE_VERSION, byAnalysis: {} };
  }
  try {
    const raw = storage.getItem(CLARIFICATIONS_STORAGE_KEY);
    if (!raw) {
      return { version: STORE_VERSION, byAnalysis: {} };
    }
    const parsed: unknown = JSON.parse(raw);
    if (!isRecord(parsed) || parsed.version !== STORE_VERSION) {
      return { version: STORE_VERSION, byAnalysis: {} };
    }
    if (!isRecord(parsed.byAnalysis)) {
      return { version: STORE_VERSION, byAnalysis: {} };
    }
    const byAnalysis: Record<string, ClarificationRecords> = {};
    for (const [analysisKey, entries] of Object.entries(parsed.byAnalysis)) {
      byAnalysis[analysisKey] = sanitizeRecordsMap(entries);
    }
    return { version: STORE_VERSION, byAnalysis };
  } catch {
    return { version: STORE_VERSION, byAnalysis: {} };
  }
}

export function loadClarificationsForAnalysis(
  analysisKey: string,
  storage: StorageLike | null = getDefaultStorage()
): ClarificationRecords {
  if (!analysisKey.trim()) return {};
  const store = readStore(storage);
  return { ...(store.byAnalysis[analysisKey] ?? {}) };
}

export function saveClarificationsForAnalysis(
  analysisKey: string,
  records: ClarificationRecords,
  storage: StorageLike | null = getDefaultStorage()
): boolean {
  if (!storage || !analysisKey.trim()) return false;
  try {
    const store = readStore(storage);
    const nextByAnalysis: Record<string, ClarificationRecords> = {
      ...store.byAnalysis,
    };
    delete nextByAnalysis[analysisKey];
    nextByAnalysis[analysisKey] = sanitizeRecordsMap(records);

    // Keep storage bounded to the most recently updated analyses.
    const keys = Object.keys(nextByAnalysis);
    if (keys.length > MAX_STORED_ANALYSES) {
      const overflow = keys.length - MAX_STORED_ANALYSES;
      for (let i = 0; i < overflow; i++) {
        delete nextByAnalysis[keys[i]];
      }
    }

    const payload: PersistedClarificationStore = {
      version: STORE_VERSION,
      byAnalysis: nextByAnalysis,
    };
    storage.setItem(CLARIFICATIONS_STORAGE_KEY, JSON.stringify(payload));
    return true;
  } catch {
    return false;
  }
}
