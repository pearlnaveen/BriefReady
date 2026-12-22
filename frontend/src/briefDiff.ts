import type { BriefDraft } from "./types";

export type BriefSectionKey =
  | "project_title"
  | "objective"
  | "scope_summary"
  | "confirmed_scope"
  | "unresolved_fields"
  | "assumptions";

export type DiffKind = "unchanged" | "added" | "removed" | "modified";

export interface UnifiedDiffLine {
  kind: "unchanged" | "added" | "removed";
  text: string;
  origLine: number | null;
  editLine: number | null;
}

export interface SideBySideDiffRow {
  kind: DiffKind;
  leftText: string | null;
  rightText: string | null;
  origLine: number | null;
  editLine: number | null;
}

export interface SectionDiff {
  key: BriefSectionKey;
  label: string;
  status: DiffKind;
  addedCount: number;
  removedCount: number;
  modifiedCount: number;
  unifiedLines: UnifiedDiffLine[];
  sideBySideRows: SideBySideDiffRow[];
}

export interface BriefDiffSummary {
  addedLines: number;
  removedLines: number;
  modifiedLines: number;
  changedSections: number;
  totalSections: number;
  totalChanges: number;
}

export interface BriefComparison {
  hasChanges: boolean;
  summary: BriefDiffSummary;
  sections: SectionDiff[];
}

const SECTION_DEFS: ReadonlyArray<{
  key: BriefSectionKey;
  label: string;
  isList: boolean;
}> = [
  { key: "project_title", label: "Project title", isList: false },
  { key: "objective", label: "Objective", isList: false },
  { key: "scope_summary", label: "Scope summary", isList: false },
  { key: "confirmed_scope", label: "Confirmed scope", isList: true },
  { key: "unresolved_fields", label: "To be confirmed", isList: true },
  { key: "assumptions", label: "Assumptions", isList: true },
];

// Bound DP table allocations so huge rewritten briefs remain fast and responsive.
const MAX_LCS_CELLS = 250_000;

export function cloneBriefDraft(source: BriefDraft): BriefDraft {
  return {
    project_title: source.project_title ?? "",
    objective: source.objective ?? "",
    scope_summary: source.scope_summary ?? "",
    confirmed_scope: Array.isArray(source.confirmed_scope)
      ? [...source.confirmed_scope]
      : [],
    unresolved_fields: Array.isArray(source.unresolved_fields)
      ? [...source.unresolved_fields]
      : [],
    assumptions: Array.isArray(source.assumptions)
      ? [...source.assumptions]
      : [],
  };
}

/**
 * Create a deeply frozen, independent copy of the original AI-generated brief.
 * Manual edits must never mutate this snapshot.
 */
export function createImmutableBriefSnapshot(
  source: BriefDraft
): Readonly<BriefDraft> {
  const copy = cloneBriefDraft(source);
  Object.freeze(copy.confirmed_scope);
  Object.freeze(copy.unresolved_fields);
  Object.freeze(copy.assumptions);
  return Object.freeze(copy);
}

export function normalizeLineEndings(text: string): string {
  return text.replace(/\r\n?/g, "\n");
}

function normalizeForComparison(line: string): string {
  return line.trim().replace(/\s+/g, " ");
}

function splitScalarLines(text: string): string[] {
  const normalized = normalizeLineEndings(text ?? "");
  if (!normalized.trim()) return [];
  const rawLines = normalized.split("\n");
  const result: string[] = [];
  let pendingBlank = false;

  for (const rawLine of rawLines) {
    if (!rawLine.trim()) {
      if (result.length > 0) {
        pendingBlank = true;
      }
      continue;
    }
    if (pendingBlank) {
      result.push("");
      pendingBlank = false;
    }
    result.push(rawLine.trimEnd());
  }

  return result;
}

function splitListLines(items: readonly string[]): string[] {
  if (!Array.isArray(items)) return [];
  const result: string[] = [];
  for (const item of items) {
    const subLines = splitScalarLines(item);
    for (const line of subLines) {
      if (line.trim()) {
        result.push(line);
      }
    }
  }
  return result;
}

interface RawOp {
  kind: "unchanged" | "removed" | "added";
  text: string;
  origLine: number | null;
  editLine: number | null;
}

/**
 * Compute deterministic line diff operations using prefix/suffix trimming plus
 * dynamic-programming LCS (with an O(n+m) fallback for very large edits).
 */
function computeRawDiffOps(
  originalLines: string[],
  editedLines: string[]
): RawOp[] {
  const normA = originalLines.map(normalizeForComparison);
  const normB = editedLines.map(normalizeForComparison);

  let prefix = 0;
  const minLen = Math.min(normA.length, normB.length);
  while (prefix < minLen && normA[prefix] === normB[prefix]) {
    prefix += 1;
  }

  let suffix = 0;
  while (
    suffix < normA.length - prefix &&
    suffix < normB.length - prefix &&
    normA[normA.length - 1 - suffix] === normB[normB.length - 1 - suffix]
  ) {
    suffix += 1;
  }

  const ops: RawOp[] = [];

  for (let i = 0; i < prefix; i++) {
    ops.push({
      kind: "unchanged",
      text: originalLines[i],
      origLine: i + 1,
      editLine: i + 1,
    });
  }

  const midALen = normA.length - prefix - suffix;
  const midBLen = normB.length - prefix - suffix;

  if (midALen === 0) {
    for (let j = 0; j < midBLen; j++) {
      ops.push({
        kind: "added",
        text: editedLines[prefix + j],
        origLine: null,
        editLine: prefix + j + 1,
      });
    }
  } else if (midBLen === 0) {
    for (let i = 0; i < midALen; i++) {
      ops.push({
        kind: "removed",
        text: originalLines[prefix + i],
        origLine: prefix + i + 1,
        editLine: null,
      });
    }
  } else if (midALen * midBLen <= MAX_LCS_CELLS) {
    const stride = midBLen + 1;
    const dp = new Uint32Array((midALen + 1) * stride);

    for (let i = midALen - 1; i >= 0; i--) {
      for (let j = midBLen - 1; j >= 0; j--) {
        const idx = i * stride + j;
        if (normA[prefix + i] === normB[prefix + j]) {
          dp[idx] = dp[(i + 1) * stride + (j + 1)] + 1;
        } else {
          const down = dp[(i + 1) * stride + j];
          const right = dp[i * stride + (j + 1)];
          dp[idx] = down >= right ? down : right;
        }
      }
    }

    let i = 0;
    let j = 0;
    while (i < midALen && j < midBLen) {
      if (normA[prefix + i] === normB[prefix + j]) {
        ops.push({
          kind: "unchanged",
          text: originalLines[prefix + i],
          origLine: prefix + i + 1,
          editLine: prefix + j + 1,
        });
        i += 1;
        j += 1;
      } else if (
        dp[(i + 1) * stride + j] >= dp[i * stride + (j + 1)]
      ) {
        ops.push({
          kind: "removed",
          text: originalLines[prefix + i],
          origLine: prefix + i + 1,
          editLine: null,
        });
        i += 1;
      } else {
        ops.push({
          kind: "added",
          text: editedLines[prefix + j],
          origLine: null,
          editLine: prefix + j + 1,
        });
        j += 1;
      }
    }

    while (i < midALen) {
      ops.push({
        kind: "removed",
        text: originalLines[prefix + i],
        origLine: prefix + i + 1,
        editLine: null,
      });
      i += 1;
    }

    while (j < midBLen) {
      ops.push({
        kind: "added",
        text: editedLines[prefix + j],
        origLine: null,
        editLine: prefix + j + 1,
      });
      j += 1;
    }
  } else {
    // O(n + m) linear fallback when the changed window exceeds the DP cell cap.
    for (let i = 0; i < midALen; i++) {
      ops.push({
        kind: "removed",
        text: originalLines[prefix + i],
        origLine: prefix + i + 1,
        editLine: null,
      });
    }
    for (let j = 0; j < midBLen; j++) {
      ops.push({
        kind: "added",
        text: editedLines[prefix + j],
        origLine: null,
        editLine: prefix + j + 1,
      });
    }
  }

  for (let k = 0; k < suffix; k++) {
    const aIdx = normA.length - suffix + k;
    const bIdx = normB.length - suffix + k;
    ops.push({
      kind: "unchanged",
      text: originalLines[aIdx],
      origLine: aIdx + 1,
      editLine: bIdx + 1,
    });
  }

  return ops;
}

function buildSideBySideRows(ops: RawOp[]): {
  rows: SideBySideDiffRow[];
  addedCount: number;
  removedCount: number;
  modifiedCount: number;
} {
  const rows: SideBySideDiffRow[] = [];
  let addedCount = 0;
  let removedCount = 0;
  let modifiedCount = 0;
  let idx = 0;

  while (idx < ops.length) {
    const current = ops[idx];
    if (current.kind === "unchanged") {
      rows.push({
        kind: "unchanged",
        leftText: current.text,
        rightText: current.text,
        origLine: current.origLine,
        editLine: current.editLine,
      });
      idx += 1;
      continue;
    }

    const removedGroup: RawOp[] = [];
    const addedGroup: RawOp[] = [];

    while (idx < ops.length && ops[idx].kind !== "unchanged") {
      if (ops[idx].kind === "removed") {
        removedGroup.push(ops[idx]);
      } else {
        addedGroup.push(ops[idx]);
      }
      idx += 1;
    }

    const pairedCount = Math.min(removedGroup.length, addedGroup.length);
    for (let p = 0; p < pairedCount; p++) {
      rows.push({
        kind: "modified",
        leftText: removedGroup[p].text,
        rightText: addedGroup[p].text,
        origLine: removedGroup[p].origLine,
        editLine: addedGroup[p].editLine,
      });
      modifiedCount += 1;
    }

    for (let r = pairedCount; r < removedGroup.length; r++) {
      rows.push({
        kind: "removed",
        leftText: removedGroup[r].text,
        rightText: null,
        origLine: removedGroup[r].origLine,
        editLine: null,
      });
      removedCount += 1;
    }

    for (let a = pairedCount; a < addedGroup.length; a++) {
      rows.push({
        kind: "added",
        leftText: null,
        rightText: addedGroup[a].text,
        origLine: null,
        editLine: addedGroup[a].editLine,
      });
      addedCount += 1;
    }
  }

  return { rows, addedCount, removedCount, modifiedCount };
}

function classifySectionStatus(
  addedCount: number,
  removedCount: number,
  modifiedCount: number
): DiffKind {
  if (addedCount === 0 && removedCount === 0 && modifiedCount === 0) {
    return "unchanged";
  }
  if (modifiedCount > 0) {
    return "modified";
  }
  if (addedCount > 0 && removedCount === 0) {
    return "added";
  }
  if (removedCount > 0 && addedCount === 0) {
    return "removed";
  }
  return "modified";
}

/**
 * Compare an immutable original AI-generated brief against an edited brief
 * without mutating either input.
 */
export function compareBriefDrafts(
  original: Readonly<BriefDraft> | null | undefined,
  edited: Readonly<BriefDraft> | null | undefined
): BriefComparison {
  const safeOriginal = original ?? {
    project_title: "",
    objective: "",
    scope_summary: "",
    confirmed_scope: [],
    unresolved_fields: [],
    assumptions: [],
  };
  const safeEdited = edited ?? {
    project_title: "",
    objective: "",
    scope_summary: "",
    confirmed_scope: [],
    unresolved_fields: [],
    assumptions: [],
  };

  let addedLines = 0;
  let removedLines = 0;
  let modifiedLines = 0;
  let changedSections = 0;

  const sections: SectionDiff[] = SECTION_DEFS.map((def) => {
    const originalLines = def.isList
      ? splitListLines(safeOriginal[def.key] as string[])
      : splitScalarLines(safeOriginal[def.key] as string);
    const editedLines = def.isList
      ? splitListLines(safeEdited[def.key] as string[])
      : splitScalarLines(safeEdited[def.key] as string);

    const ops = computeRawDiffOps(originalLines, editedLines);
    const { rows, addedCount, removedCount, modifiedCount } =
      buildSideBySideRows(ops);
    const status = classifySectionStatus(
      addedCount,
      removedCount,
      modifiedCount
    );

    addedLines += addedCount;
    removedLines += removedCount;
    modifiedLines += modifiedCount;
    if (status !== "unchanged") {
      changedSections += 1;
    }

    return {
      key: def.key,
      label: def.label,
      status,
      addedCount,
      removedCount,
      modifiedCount,
      unifiedLines: ops,
      sideBySideRows: rows,
    };
  });

  const totalChanges = addedLines + removedLines + modifiedLines;

  return {
    hasChanges: totalChanges > 0,
    summary: {
      addedLines,
      removedLines,
      modifiedLines,
      changedSections,
      totalSections: SECTION_DEFS.length,
      totalChanges,
    },
    sections,
  };
}
