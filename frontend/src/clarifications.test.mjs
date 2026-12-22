import assert from "node:assert/strict";
import { describe, it } from "node:test";
import {
  CLARIFICATIONS_STORAGE_KEY,
  buildDecisionItems,
  clearClarificationAnswer,
  computeAnalysisKey,
  computeDecisionId,
  getClarificationCounts,
  loadClarificationsForAnalysis,
  reopenClarificationDecision,
  resolveClarificationDecision,
  saveClarificationAnswer,
  saveClarificationsForAnalysis,
} from "./clarifications.ts";
import { evaluateProjectReadiness } from "./readiness.ts";

function makeMemoryStorage() {
  const map = new Map();
  return {
    getItem: (key) => (map.has(key) ? map.get(key) : null),
    setItem: (key, value) => {
      map.set(key, String(value));
    },
    removeItem: (key) => {
      map.delete(key);
    },
    _dump: () => map,
  };
}

function makeAnalysis(overrides = {}) {
  return {
    original_request:
      "Build a clinic booking app where patients schedule appointments.",
    requirements: [
      {
        id: "REQ-001",
        category: "Functional",
        statement: "Allow patients to schedule appointments.",
        status: "confirmed",
        evidence_quote: "patients schedule appointments",
        explanation: "Explicitly requested.",
        client_question: null,
      },
    ],
    ambiguity_flags: [],
    unresolved_decisions: [
      {
        decision: "Appointment duration",
        why_it_matters: "Defines calendar slot generation.",
        suggested_question: "What is the standard appointment duration?",
        priority: "high",
      },
      {
        decision: "Cancellation policy",
        why_it_matters: "Affects booking rules and notifications.",
        suggested_question: "How far in advance can patients cancel?",
        priority: "medium",
      },
    ],
    brief: {
      project_title: "Clinic Booking App",
      objective: "Let patients schedule appointments.",
      scope_summary: "Let patients schedule appointments.",
      confirmed_scope: ["Allow patients to schedule appointments."],
      unresolved_fields: ["Appointment duration", "Cancellation policy"],
      assumptions: [],
    },
    deliverables_checklist: [
      {
        id: "CHK-001",
        item: "Allow patients to schedule appointments.",
        detail: "Explicitly requested.",
        status: "ready",
        source_requirement_id: "REQ-001",
      },
    ],
    client_questions: [
      {
        id: "Q-001",
        question: "What is the standard appointment duration?",
        reason: "Defines calendar slot generation.",
        priority: "high",
      },
    ],
    analysis_note: "AI-generated draft.",
    ...overrides,
  };
}

describe("clarifications state & persistence", () => {
  it("generates deterministic decision IDs and handles duplicate content uniquely", () => {
    const id1 = computeDecisionId(
      "Appointment duration",
      "What is the standard appointment duration?"
    );
    const id2 = computeDecisionId(
      "  appointment   duration ",
      "what is the standard appointment duration?  "
    );
    assert.equal(id1, id2);
    assert.match(id1, /^dec-[0-9a-f]{8}$/);

    const analysis = makeAnalysis({
      unresolved_decisions: [
        {
          decision: "Same decision",
          why_it_matters: "Impact A",
          suggested_question: "Same question?",
          priority: "high",
        },
        {
          decision: "Same decision",
          why_it_matters: "Impact B",
          suggested_question: "Same question?",
          priority: "low",
        },
      ],
    });
    const items = buildDecisionItems(analysis);
    assert.equal(items.length, 2);
    assert.notEqual(items[0].decisionId, items[1].decisionId);
  });

  it("saves an answer and rejects empty or whitespace-only answers", () => {
    const analysis = makeAnalysis();
    const items = buildDecisionItems(analysis);
    const target = items[0];

    const rejected = saveClarificationAnswer(
      {},
      target.decisionId,
      target.suggestedQuestion,
      "   "
    );
    assert.equal(rejected.ok, false);
    assert.ok(rejected.error);
    assert.deepEqual(rejected.records, {});

    const saved = saveClarificationAnswer(
      {},
      target.decisionId,
      target.suggestedQuestion,
      "30 minutes per slot",
      "2026-12-22T10:00:00.000Z"
    );
    assert.equal(saved.ok, true);
    assert.equal(saved.records[target.decisionId].answer, "30 minutes per slot");
    assert.equal(saved.records[target.decisionId].status, "pending");
  });

  it("edits a saved answer without altering original AnalysisResponse", () => {
    const analysis = makeAnalysis();
    const snapshot = JSON.stringify(analysis);
    const target = buildDecisionItems(analysis)[0];

    const first = saveClarificationAnswer(
      {},
      target.decisionId,
      target.suggestedQuestion,
      "30 minutes",
      "2026-12-22T10:00:00.000Z"
    );
    const edited = saveClarificationAnswer(
      first.records,
      target.decisionId,
      target.suggestedQuestion,
      "45 minutes for new patients, 30 for follow-ups",
      "2026-12-22T10:05:00.000Z"
    );

    assert.equal(edited.ok, true);
    assert.equal(
      edited.records[target.decisionId].answer,
      "45 minutes for new patients, 30 for follow-ups"
    );
    assert.equal(JSON.stringify(analysis), snapshot);
  });

  it("rejects resolving a decision with an empty answer, resolves with valid text, and reopens cleanly", () => {
    const analysis = makeAnalysis();
    const target = buildDecisionItems(analysis)[0];

    const badResolve = resolveClarificationDecision(
      {},
      target.decisionId,
      target.suggestedQuestion,
      ""
    );
    assert.equal(badResolve.ok, false);

    const resolved = resolveClarificationDecision(
      {},
      target.decisionId,
      target.suggestedQuestion,
      "30 minutes",
      "2026-12-22T10:10:00.000Z"
    );
    assert.equal(resolved.ok, true);
    assert.equal(resolved.records[target.decisionId].status, "resolved");

    const reopened = reopenClarificationDecision(
      resolved.records,
      target.decisionId,
      target.suggestedQuestion,
      "2026-12-22T10:15:00.000Z"
    );
    assert.equal(reopened[target.decisionId].status, "pending");
    assert.equal(reopened[target.decisionId].answer, "30 minutes");

    const cleared = clearClarificationAnswer(
      reopened,
      target.decisionId,
      target.suggestedQuestion,
      "2026-12-22T10:20:00.000Z"
    );
    assert.equal(cleared[target.decisionId].status, "pending");
    assert.equal(cleared[target.decisionId].answer, "");
  });

  it("persists answers across reloads and isolates unrelated analyses", () => {
    const storage = makeMemoryStorage();
    const analysisA = makeAnalysis();
    const analysisB = makeAnalysis({
      original_request: "Build an online portfolio with an About page.",
      unresolved_decisions: [
        {
          decision: "Portfolio layout style",
          why_it_matters: "Shapes page structure.",
          suggested_question: "Grid or list project gallery?",
          priority: "medium",
        },
      ],
    });

    const keyA = computeAnalysisKey(analysisA.original_request);
    const keyB = computeAnalysisKey(analysisB.original_request);
    assert.notEqual(keyA, keyB);

    const decA = buildDecisionItems(analysisA)[0];
    const savedA = resolveClarificationDecision(
      {},
      decA.decisionId,
      decA.suggestedQuestion,
      "30 minutes"
    );
    assert.equal(saveClarificationsForAnalysis(keyA, savedA.records, storage), true);

    const reloadedA = loadClarificationsForAnalysis(keyA, storage);
    const reloadedB = loadClarificationsForAnalysis(keyB, storage);

    assert.equal(reloadedA[decA.decisionId].answer, "30 minutes");
    assert.equal(reloadedA[decA.decisionId].status, "resolved");
    assert.deepEqual(reloadedB, {});
  });

  it("handles corrupted or unavailable storage gracefully and downgrades empty resolved records", () => {
    const badJsonStorage = makeMemoryStorage();
    badJsonStorage.setItem(CLARIFICATIONS_STORAGE_KEY, "{not valid json!!!");
    assert.deepEqual(loadClarificationsForAnalysis("req-12345678", badJsonStorage), {});

    const wrongVersionStorage = makeMemoryStorage();
    wrongVersionStorage.setItem(
      CLARIFICATIONS_STORAGE_KEY,
      JSON.stringify({ version: 99, byAnalysis: { "req-12345678": {} } })
    );
    assert.deepEqual(
      loadClarificationsForAnalysis("req-12345678", wrongVersionStorage),
      {}
    );

    const throwingStorage = {
      getItem: () => {
        throw new Error("SecurityError");
      },
      setItem: () => {
        throw new Error("QuotaExceededError");
      },
    };
    assert.deepEqual(loadClarificationsForAnalysis("req-12345678", throwingStorage), {});
    assert.equal(saveClarificationsForAnalysis("req-12345678", {}, throwingStorage), false);

    // Tampered storage where status=resolved but answer=""
    const tamperedStorage = makeMemoryStorage();
    tamperedStorage.setItem(
      CLARIFICATIONS_STORAGE_KEY,
      JSON.stringify({
        version: 1,
        byAnalysis: {
          "req-12345678": {
            "dec-00000001": {
              decisionId: "dec-00000001",
              question: "Q?",
              answer: "   ",
              status: "resolved",
              updatedAt: "2026-12-22T10:00:00.000Z",
            },
          },
        },
      })
    );
    const sanitized = loadClarificationsForAnalysis("req-12345678", tamperedStorage);
    assert.equal(sanitized["dec-00000001"].status, "pending");
  });

  it("recalculates project readiness when decisions are resolved and reopened without clearing missing/ambiguity items", () => {
    const analysis = makeAnalysis();
    const items = buildDecisionItems(analysis);
    assert.equal(getClarificationCounts(items).pending, 2);

    const initial = evaluateProjectReadiness(analysis, {});
    assert.equal(initial.status, "NEEDS_CLARIFICATION");
    assert.equal(initial.counts.unresolvedDecisions, 2);
    assert.equal(initial.counts.resolvedDecisions, 0);

    // Resolve first decision (also matches Q-001)
    let records = resolveClarificationDecision(
      {},
      items[0].decisionId,
      items[0].suggestedQuestion,
      "30 minutes"
    ).records;
    const partial = evaluateProjectReadiness(analysis, records);
    assert.equal(partial.status, "NEEDS_CLARIFICATION");
    assert.equal(partial.counts.unresolvedDecisions, 1);
    assert.equal(partial.counts.resolvedDecisions, 1);
    assert.equal(partial.recommendations.length, 1);

    // Resolve second decision -> project becomes READY
    records = resolveClarificationDecision(
      records,
      items[1].decisionId,
      items[1].suggestedQuestion,
      "24 hours notice required"
    ).records;
    const ready = evaluateProjectReadiness(analysis, records);
    assert.equal(ready.status, "READY");
    assert.equal(ready.counts.unresolvedDecisions, 0);
    assert.equal(ready.counts.resolvedDecisions, 2);
    assert.equal(ready.recommendations.length, 0);

    // Reopening restores blocker immediately
    records = reopenClarificationDecision(
      records,
      items[1].decisionId,
      items[1].suggestedQuestion
    );
    const reopenedReadiness = evaluateProjectReadiness(analysis, records);
    assert.equal(reopenedReadiness.status, "NEEDS_CLARIFICATION");
    assert.equal(reopenedReadiness.counts.unresolvedDecisions, 1);
    assert.equal(reopenedReadiness.counts.resolvedDecisions, 1);

    // Missing requirement keeps INCOMPLETE even when all decisions are resolved
    const withMissingAndAmbiguity = makeAnalysis({
      original_request:
        "Build a modern clinic booking app where patients schedule appointments.",
      requirements: [
        ...makeAnalysis().requirements,
        {
          id: "REQ-002",
          category: "Security",
          statement: "Specify patient authentication method.",
          status: "missing",
          evidence_quote: null,
          explanation: "Not specified.",
          client_question: "How should patients log in?",
        },
      ],
      ambiguity_flags: [
        {
          term: "modern",
          evidence_quote: "modern",
          why_unclear: "Subjective visual descriptor.",
          clarification_needed: "Share visual design references.",
        },
      ],
    });
    const bothResolved = resolveClarificationDecision(
      resolveClarificationDecision(
        {},
        items[0].decisionId,
        items[0].suggestedQuestion,
        "30 minutes"
      ).records,
      items[1].decisionId,
      items[1].suggestedQuestion,
      "24 hours"
    ).records;
    const stillIncomplete = evaluateProjectReadiness(
      withMissingAndAmbiguity,
      bothResolved
    );
    assert.equal(stillIncomplete.status, "INCOMPLETE");
    assert.equal(stillIncomplete.counts.missing, 1);
    assert.equal(stillIncomplete.counts.ambiguityFlags, 1);
    assert.ok(
      stillIncomplete.recommendations.some((r) => r.source === "missing")
    );
    assert.ok(
      stillIncomplete.recommendations.some((r) => r.source === "ambiguity")
    );
  });
});
