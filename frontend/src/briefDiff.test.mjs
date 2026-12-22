import assert from "node:assert/strict";
import { describe, it } from "node:test";
import {
  cloneBriefDraft,
  compareBriefDrafts,
  createImmutableBriefSnapshot,
} from "./briefDiff.ts";
import {
  buildDecisionItems,
  computeAnalysisKey,
  loadClarificationsForAnalysis,
  resolveClarificationDecision,
  saveClarificationsForAnalysis,
} from "./clarifications.ts";
import { evaluateProjectReadiness } from "./readiness.ts";

function makeBrief(overrides = {}) {
  return {
    project_title: "Document Portal",
    objective: "Allow teams to upload and search project documents.",
    scope_summary: "Build a document upload and search portal.",
    confirmed_scope: [
      "Users can upload project documents.",
      "Users can search document contents.",
    ],
    unresolved_fields: ["Maximum upload size."],
    assumptions: [],
    ...overrides,
  };
}

function makeMemoryStorage() {
  const map = new Map();
  return {
    getItem: (k) => (map.has(k) ? map.get(k) : null),
    setItem: (k, v) => {
      map.set(k, String(v));
    },
  };
}

describe("briefDiff", () => {
  it("reports no changes when original and edited briefs are identical", () => {
    const original = createImmutableBriefSnapshot(makeBrief());
    const edited = cloneBriefDraft(original);
    const diff = compareBriefDrafts(original, edited);

    assert.equal(diff.hasChanges, false);
    assert.equal(diff.summary.addedLines, 0);
    assert.equal(diff.summary.removedLines, 0);
    assert.equal(diff.summary.modifiedLines, 0);
    assert.equal(diff.summary.changedSections, 0);
    assert.equal(diff.summary.totalChanges, 0);
  });

  it("detects added paragraphs and list items", () => {
    const original = createImmutableBriefSnapshot(makeBrief());
    const edited = cloneBriefDraft(original);
    edited.confirmed_scope.push("Users can preview matching PDF documents.");
    edited.assumptions.push("Initial deployment targets web browsers.");

    const diff = compareBriefDrafts(original, edited);
    assert.equal(diff.hasChanges, true);
    assert.equal(diff.summary.addedLines, 2);
    assert.equal(diff.summary.removedLines, 0);
    assert.equal(diff.summary.modifiedLines, 0);
    assert.equal(diff.summary.changedSections, 2);

    const scopeSection = diff.sections.find((s) => s.key === "confirmed_scope");
    assert.equal(scopeSection.status, "added");
    assert.equal(scopeSection.addedCount, 1);
  });

  it("detects removed paragraphs and list items", () => {
    const original = createImmutableBriefSnapshot(makeBrief());
    const edited = cloneBriefDraft(original);
    edited.unresolved_fields = [];

    const diff = compareBriefDrafts(original, edited);
    assert.equal(diff.hasChanges, true);
    assert.equal(diff.summary.removedLines, 1);
    assert.equal(diff.summary.addedLines, 0);
    assert.equal(diff.summary.changedSections, 1);

    const tbc = diff.sections.find((s) => s.key === "unresolved_fields");
    assert.equal(tbc.status, "removed");
    assert.equal(tbc.unifiedLines[0].kind, "removed");
  });

  it("detects modified paragraphs cleanly in side-by-side and unified views", () => {
    const original = createImmutableBriefSnapshot(makeBrief());
    const edited = cloneBriefDraft(original);
    edited.objective = "Enable project teams to upload, index, and search documents.";

    const diff = compareBriefDrafts(original, edited);
    assert.equal(diff.hasChanges, true);
    assert.equal(diff.summary.modifiedLines, 1);
    assert.equal(diff.summary.changedSections, 1);

    const obj = diff.sections.find((s) => s.key === "objective");
    assert.equal(obj.status, "modified");
    assert.equal(obj.sideBySideRows[0].kind, "modified");
    assert.equal(obj.sideBySideRows[0].leftText, original.objective);
    assert.equal(obj.sideBySideRows[0].rightText, edited.objective);
    assert.deepEqual(
      obj.unifiedLines.map((l) => l.kind),
      ["removed", "added"]
    );
  });

  it("tracks multiple simultaneous changes across sections", () => {
    const original = createImmutableBriefSnapshot(makeBrief());
    const edited = cloneBriefDraft(original);
    edited.project_title = "Enterprise Document Portal";
    edited.scope_summary = "Build a searchable document workspace.\nInclude viewer controls.";
    edited.confirmed_scope = ["Users can upload project documents."];
    edited.assumptions = ["SSO deferred to phase 2."];

    const diff = compareBriefDrafts(original, edited);
    assert.equal(diff.hasChanges, true);
    assert.equal(diff.summary.changedSections, 4);
    assert.ok(diff.summary.modifiedLines >= 2);
    assert.ok(diff.summary.addedLines >= 2);
    assert.ok(diff.summary.removedLines >= 1);
  });

  it("normalizes CRLF/LF newlines and ignores whitespace-only differences", () => {
    const original = createImmutableBriefSnapshot(
      makeBrief({
        objective: "Line one.\r\nLine two.   \r\n\r\n",
      })
    );
    const edited = cloneBriefDraft(original);
    edited.objective = "  Line one.\nLine   two.\n";
    edited.confirmed_scope = [
      "Users can upload   project documents.  ",
      "Users can search document contents.",
    ];

    const diff = compareBriefDrafts(original, edited);
    assert.equal(diff.hasChanges, false);
    assert.equal(diff.summary.totalChanges, 0);
  });

  it("handles empty original brief and empty edited brief safely", () => {
    const empty = makeBrief({
      project_title: "",
      objective: "",
      scope_summary: "",
      confirmed_scope: [],
      unresolved_fields: [],
      assumptions: [],
    });
    const populated = makeBrief();

    const addedAll = compareBriefDrafts(empty, populated);
    assert.equal(addedAll.hasChanges, true);
    assert.equal(addedAll.summary.removedLines, 0);
    assert.equal(addedAll.summary.addedLines, 6);

    const removedAll = compareBriefDrafts(populated, empty);
    assert.equal(removedAll.hasChanges, true);
    assert.equal(removedAll.summary.addedLines, 0);
    assert.equal(removedAll.summary.removedLines, 6);
  });

  it("handles large briefs efficiently (including the >250k cell fallback path)", () => {
    const lines = Array.from({ length: 600 }, (_, i) => `Requirement line #${i + 1}`);
    const original = createImmutableBriefSnapshot(
      makeBrief({
        objective: lines.join("\n"),
      })
    );
    const edited = cloneBriefDraft(original);
    const rewritten = lines.map((line, i) => `Updated ${line} (${i})`);
    edited.objective = rewritten.join("\n");

    const start = Date.now();
    const diff = compareBriefDrafts(original, edited);
    const elapsedMs = Date.now() - start;

    assert.equal(diff.hasChanges, true);
    assert.equal(diff.summary.modifiedLines, 600);
    assert.ok(elapsedMs < 1500, `Expected fast diff, got ${elapsedMs}ms`);
  });

  it("keeps original snapshot deeply immutable and resets editable brief cleanly", () => {
    const source = makeBrief();
    const snapshot = createImmutableBriefSnapshot(source);

    assert.equal(Object.isFrozen(snapshot), true);
    assert.equal(Object.isFrozen(snapshot.confirmed_scope), true);
    assert.throws(() => {
      // @ts-expect-error verifying runtime freeze
      snapshot.project_title = "Mutated";
    }, TypeError);
    assert.throws(() => {
      snapshot.confirmed_scope.push("Injected item");
    }, TypeError);

    // Mutating original caller input doesn't alter snapshot.
    source.confirmed_scope.push("External mutation");
    assert.equal(snapshot.confirmed_scope.length, 2);

    // Editing and then resetting restores exact original content without changing snapshot.
    const edited = cloneBriefDraft(snapshot);
    edited.project_title = "Changed Title";
    edited.confirmed_scope.push("Extra feature");
    assert.equal(compareBriefDrafts(snapshot, edited).hasChanges, true);

    const restored = cloneBriefDraft(snapshot);
    assert.equal(compareBriefDrafts(snapshot, restored).hasChanges, false);
    assert.equal(snapshot.project_title, "Document Portal");
    assert.equal(snapshot.confirmed_scope.length, 2);
  });

  it("replaces snapshot cleanly on new analysis and leaves clarification persistence & readiness unaffected", () => {
    const storage = makeMemoryStorage();
    const analysisA = {
      original_request: "Build a document upload and search website.",
      requirements: [
        {
          id: "REQ-001",
          category: "Functional",
          statement: "Allow document uploads.",
          status: "confirmed",
          evidence_quote: "document upload",
          explanation: "Explicit.",
          client_question: null,
        },
      ],
      ambiguity_flags: [],
      unresolved_decisions: [
        {
          decision: "Max upload size",
          why_it_matters: "Sets storage limits.",
          suggested_question: "What is the max file size?",
          priority: "high",
        },
      ],
      brief: makeBrief(),
      deliverables_checklist: [],
      client_questions: [],
      analysis_note: "AI-generated draft.",
    };

    const keyA = computeAnalysisKey(analysisA.original_request);
    const decA = buildDecisionItems(analysisA)[0];
    const saved = resolveClarificationDecision(
      {},
      decA.decisionId,
      decA.suggestedQuestion,
      "25 MB per file"
    );
    saveClarificationsForAnalysis(keyA, saved.records, storage);

    const snapshotA = createImmutableBriefSnapshot(analysisA.brief);
    const editedA = cloneBriefDraft(snapshotA);
    editedA.project_title = "Edited Document Portal";

    // Manual brief edit must not change readiness or persisted clarifications.
    const readinessBefore = evaluateProjectReadiness(
      analysisA,
      loadClarificationsForAnalysis(keyA, storage)
    );
    assert.equal(readinessBefore.status, "READY");
    assert.equal(
      loadClarificationsForAnalysis(keyA, storage)[decA.decisionId].answer,
      "25 MB per file"
    );

    // Resetting editable brief from snapshot leaves clarifications intact.
    const resetA = cloneBriefDraft(snapshotA);
    assert.equal(compareBriefDrafts(snapshotA, resetA).hasChanges, false);
    assert.equal(
      loadClarificationsForAnalysis(keyA, storage)[decA.decisionId].status,
      "resolved"
    );

    // New analysis creates a completely distinct snapshot.
    const briefB = makeBrief({
      project_title: "Portfolio Site",
      objective: "Showcase personal projects.",
    });
    const snapshotB = createImmutableBriefSnapshot(briefB);
    assert.equal(snapshotA.project_title, "Document Portal");
    assert.equal(snapshotB.project_title, "Portfolio Site");
    assert.notEqual(snapshotA, snapshotB);
  });
});
