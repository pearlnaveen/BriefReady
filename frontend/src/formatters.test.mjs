import assert from "node:assert/strict";
import { describe, it } from "node:test";
import {
  findQuestionContext,
  formatAcceptanceCriteriaMarkdown,
  formatChecklistCompletion,
  formatChecklistMarkdown,
  formatChecklistSpecStatus,
  formatClarificationsMarkdown,
  formatFullBriefMarkdown,
  formatQuestionsMarkdown,
  isBriefModified,
} from "./formatters.ts";
import { evaluateProjectReadiness } from "./readiness.ts";

function makeAnalysis() {
  return {
    original_request: "Build a modern clinic booking website.",
    requirements: [
      {
        id: "REQ-001",
        category: "Functional",
        statement: "Allow patients to book visits online.",
        status: "confirmed",
        evidence_quote: "clinic booking website",
        explanation: "Explicitly requested.",
        client_question: null,
      },
      {
        id: "REQ-002",
        category: "Design",
        statement: "Visual style is subjective.",
        status: "unclear",
        evidence_quote: "modern",
        explanation: "Needs visual references.",
        client_question: "Which visual style do you prefer?",
      },
    ],
    ambiguity_flags: [
      {
        term: "modern",
        evidence_quote: "modern",
        why_unclear: "Subjective term.",
        clarification_needed: "Share 2-3 reference websites.",
      },
    ],
    unresolved_decisions: [
      {
        decision: "Reminder notifications",
        why_it_matters: "Determines SMS/email integration scope.",
        suggested_question: "Should patients receive SMS or email reminders?",
        priority: "high",
      },
    ],
    brief: {
      project_title: "Clinic Booking Website",
      objective: "Let patients book visits online.",
      scope_summary: "Build a clinic booking website.",
      confirmed_scope: ["Allow patients to book visits online."],
      unresolved_fields: ["Reminder notifications"],
      assumptions: [],
    },
    deliverables_checklist: [
      {
        id: "CHK-001",
        item: "Booking website",
        detail: "Online appointment booking.",
        status: "ready",
        source_requirement_id: "REQ-001",
      },
      {
        id: "CHK-002",
        item: "Visual direction",
        detail: "Define modern styling.",
        status: "to_confirm",
        source_requirement_id: "REQ-002",
      },
    ],
    client_questions: [
      {
        id: "Q-001",
        question: "Should patients receive SMS or email reminders?",
        reason: "Determines SMS/email integration scope.",
        priority: "high",
      },
      {
        id: "Q-002",
        question: "Share 2-3 reference websites.",
        reason: "Subjective term.",
        priority: "medium",
      },
    ],
    analysis_note: "AI-generated draft. Review and confirm all details with the client.",
  };
}

describe("formatters & Markdown export", () => {
  it("detects brief modifications across scalar and array fields", () => {
    const analysis = makeAnalysis();
    assert.equal(isBriefModified(analysis.brief, analysis.brief), false);
    assert.equal(
      isBriefModified({ ...analysis.brief, objective: "Changed." }, analysis.brief),
      true
    );
    assert.equal(
      isBriefModified(
        { ...analysis.brief, assumptions: ["Assumes web only"] },
        analysis.brief
      ),
      true
    );
  });

  it("formats checklist items with Markdown [x]/[ ], separate spec status, and completion progress", () => {
    const analysis = makeAnalysis();
    assert.equal(formatChecklistSpecStatus("ready"), "Confirmed scope");
    assert.equal(formatChecklistSpecStatus("to_confirm"), "Needs confirmation");
    assert.equal(formatChecklistCompletion({}, "CHK-001"), "Not started");
    assert.equal(
      formatChecklistCompletion({ "CHK-001": true }, "CHK-001"),
      "Completed"
    );
    assert.equal(
      formatChecklistCompletion(null, "CHK-001"),
      "Status unavailable"
    );

    const md = formatChecklistMarkdown(analysis.deliverables_checklist, {
      "CHK-001": true,
    });
    assert.match(
      md,
      /- \[x\] Booking website \[REQ-001\] \(Confirmed scope · Completed\)/
    );
    assert.match(
      md,
      /- \[ \] Visual direction \[REQ-002\] \(Needs confirmation · Not started\)/
    );
    assert.doesNotMatch(md, /\bREADY\b/);

    // Missing completion map must not assume completion.
    const mdNoProgress = formatChecklistMarkdown(
      analysis.deliverables_checklist,
      null
    );
    assert.match(mdNoProgress, /Confirmed scope · Status unavailable/);
    assert.doesNotMatch(mdNoProgress, /\[x\]/);

    // Confirmed checklist items never mark project READY while decisions stay open.
    const readiness = evaluateProjectReadiness(analysis, {});
    assert.equal(readiness.status, "NEEDS_CLARIFICATION");

    assert.equal(
      formatChecklistMarkdown([], {}),
      "- (No deliverables generated)"
    );
  });

  it("formats client questions with priority and evidence context", () => {
    const analysis = makeAnalysis();
    const ctx = findQuestionContext(analysis.client_questions[1], analysis);
    assert.equal(ctx?.quote, "modern");

    const md = formatQuestionsMarkdown(analysis.client_questions, analysis);
    assert.match(md, /1\. \[HIGH\] Should patients receive SMS or email reminders\?/);
    assert.match(md, /Evidence: "modern"/);
  });

  it("formats clarification responses and separates them cleanly from original AI evidence", () => {
    assert.equal(
      formatClarificationsMarkdown([]),
      "No unresolved decisions recorded."
    );

    const analysis = makeAnalysis();
    const mdWithoutClarifications = formatFullBriefMarkdown(
      analysis.brief,
      analysis.deliverables_checklist,
      { "CHK-001": true },
      analysis.client_questions,
      analysis,
      false,
      []
    );
    assert.doesNotMatch(mdWithoutClarifications, /## Client Clarification Responses/);

    const mdWithClarifications = formatFullBriefMarkdown(
      analysis.brief,
      analysis.deliverables_checklist,
      { "CHK-001": true },
      analysis.client_questions,
      analysis,
      true,
      [
        {
          decisionId: "dec-12345678",
          decision: "Reminder notifications",
          whyItMatters: "Determines integration scope.",
          suggestedQuestion: "Should patients receive SMS or email reminders?",
          priority: "high",
          record: {
            decisionId: "dec-12345678",
            question: "Should patients receive SMS or email reminders?",
            answer: "Email reminders 24 hours before visits.",
            status: "resolved",
            updatedAt: "2026-12-22T10:30:00Z",
          },
        },
        {
          decisionId: "dec-87654321",
          decision: "Refund policy",
          whyItMatters: "Impacts cancellation terms.",
          suggestedQuestion: "What is the refund window?",
          priority: "medium",
          record: {
            decisionId: "dec-87654321",
            question: "What is the refund window?",
            answer: "",
            status: "pending",
            updatedAt: "",
          },
        },
      ]
    );
    assert.match(mdWithClarifications, /_Status: AI-generated draft \(edited by user\)_/);
    assert.match(mdWithClarifications, /## Client Clarification Responses/);
    assert.match(mdWithClarifications, /do not modify original AI-generated requirements or evidence quotes/);
    assert.match(mdWithClarifications, /\*\*\[RESOLVED\]\*\*/);
    assert.match(mdWithClarifications, /Email reminders 24 hours before visits\./);
    assert.match(mdWithClarifications, /\*\*\[PENDING\]\*\*/);
    assert.match(mdWithClarifications, /_No client answer recorded yet\._/);
    assert.match(mdWithClarifications, /## Original Request \(Preserved\)\nBuild a modern clinic booking website\./);
  });

  it("formats two-tier acceptance criteria separately, omits empty tiers, and never changes readiness", () => {
    assert.deepEqual(formatAcceptanceCriteriaMarkdown([]), []);
    assert.deepEqual(formatAcceptanceCriteriaMarkdown(null), []);

    const analysis = makeAnalysis();
    const withCriteria = {
      ...analysis,
      acceptance_criteria: [
        {
          id: "AC-001",
          criterion: "Allow patients to book visits online.",
          basis: "explicit",
          source_requirement_id: "REQ-001",
          evidence_quote: "clinic booking website",
          requires_confirmation: false,
        },
        {
          id: "AC-002",
          criterion: "Confirm measurable pass/fail criteria for 'modern' before sign-off.",
          basis: "suggested",
          source_requirement_id: null,
          evidence_quote: null,
          requires_confirmation: true,
        },
      ],
    };

    const md = formatFullBriefMarkdown(
      withCriteria.brief,
      withCriteria.deliverables_checklist,
      {},
      withCriteria.client_questions,
      withCriteria,
      false,
      []
    );
    assert.match(md, /## Evidence-Supported Acceptance Criteria/);
    assert.match(md, /\*\*AC-001\*\* \[REQ-001\] \(Explicitly supported\)/);
    assert.match(md, /Evidence: "clinic booking website"/);
    assert.match(
      md,
      /## Suggested Acceptance Criteria \(Requires Client Confirmation\)/
    );
    assert.match(
      md,
      /\*\*AC-002\*\* \(Suggested — requires client confirmation\)/
    );

    // Omitting suggested tier omits its heading cleanly.
    const explicitOnlyLines = formatAcceptanceCriteriaMarkdown([
      withCriteria.acceptance_criteria[0],
    ]).join("\n");
    assert.match(explicitOnlyLines, /Evidence-Supported Acceptance Criteria/);
    assert.doesNotMatch(explicitOnlyLines, /Suggested Acceptance Criteria/);

    // Suggested criteria must never flip readiness to READY.
    const readiness = evaluateProjectReadiness(withCriteria, {});
    assert.equal(readiness.status, "NEEDS_CLARIFICATION");
    assert.equal(
      withCriteria.brief.confirmed_scope.includes(
        withCriteria.acceptance_criteria[1].criterion
      ),
      false
    );
  });
});
