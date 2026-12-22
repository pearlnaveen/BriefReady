import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { evaluateProjectReadiness } from "./readiness.ts";

function makeBaseAnalysis(overrides = {}) {
  return {
    original_request:
      "Build a web app with user login and a project dashboard.",
    requirements: [
      {
        id: "REQ-001",
        category: "Functional",
        statement: "Provide user login.",
        status: "confirmed",
        evidence_quote: "user login",
        explanation: "Explicitly requested.",
        client_question: null,
      },
      {
        id: "REQ-002",
        category: "Functional",
        statement: "Include a project dashboard.",
        status: "confirmed",
        evidence_quote: "project dashboard",
        explanation: "Explicitly requested.",
        client_question: null,
      },
    ],
    ambiguity_flags: [],
    unresolved_decisions: [],
    brief: {
      project_title: "Project Dashboard App",
      objective: "Build a web app with user login and a project dashboard.",
      scope_summary:
        "Build a web app with user login and a project dashboard.",
      confirmed_scope: ["Provide user login.", "Include a project dashboard."],
      unresolved_fields: [],
      assumptions: [],
    },
    deliverables_checklist: [
      {
        id: "CHK-001",
        item: "Provide user login.",
        detail: "Explicitly requested.",
        status: "ready",
        source_requirement_id: "REQ-001",
      },
    ],
    client_questions: [],
    analysis_note: "AI-generated draft.",
    ...overrides,
  };
}

describe("evaluateProjectReadiness", () => {
  it("returns empty INCOMPLETE state when no analysis exists", () => {
    const result = evaluateProjectReadiness(null);
    assert.equal(result.hasAnalysis, false);
    assert.equal(result.status, "INCOMPLETE");
    assert.deepEqual(result.recommendations, []);
    assert.equal(result.counts.confirmed, 0);
  });

  it("classifies a completely specified, verified project as READY", () => {
    const result = evaluateProjectReadiness(makeBaseAnalysis());
    assert.equal(result.hasAnalysis, true);
    assert.equal(result.status, "READY");
    assert.equal(result.label, "Ready");
    assert.equal(result.counts.confirmed, 2);
    assert.equal(result.counts.unclear, 0);
    assert.equal(result.counts.missing, 0);
    assert.equal(result.counts.unresolvedDecisions, 0);
    assert.equal(result.counts.clientQuestions, 0);
    assert.deepEqual(result.recommendations, []);
    assert.deepEqual(result.invalidIssues, []);
  });

  it("classifies project with unresolved decisions as NEEDS_CLARIFICATION even when client_questions is empty", () => {
    const analysis = makeBaseAnalysis({
      unresolved_decisions: [
        {
          decision: "Authentication method",
          why_it_matters: "Determines login security and implementation scope.",
          suggested_question: "Which authentication method should be used?",
          priority: "high",
        },
        {
          decision: "Dashboard metrics",
          why_it_matters: "Defines which KPIs must be displayed.",
          suggested_question: "Which metrics belong on the dashboard?",
          priority: "medium",
        },
      ],
      client_questions: [],
    });

    const result = evaluateProjectReadiness(analysis);
    assert.equal(result.status, "NEEDS_CLARIFICATION");
    assert.equal(result.counts.unresolvedDecisions, 2);
    assert.equal(result.counts.clientQuestions, 0);
    assert.equal(result.recommendations.length, 2);
    assert.equal(result.recommendations[0].priority, "high");
    assert.equal(
      result.recommendations[0].text,
      "Which authentication method should be used?"
    );
  });

  it("classifies project with missing requirements as INCOMPLETE even when client_questions is empty", () => {
    const analysis = makeBaseAnalysis({
      requirements: [
        ...makeBaseAnalysis().requirements,
        {
          id: "REQ-003",
          category: "Delivery",
          statement: "Specify deployment environment.",
          status: "missing",
          evidence_quote: null,
          explanation: "Not stated in the request.",
          client_question: "Where should the application be hosted?",
        },
      ],
      client_questions: [],
    });

    const result = evaluateProjectReadiness(analysis);
    assert.equal(result.status, "INCOMPLETE");
    assert.equal(result.counts.missing, 1);
    assert.equal(result.recommendations[0].source, "missing");
    assert.equal(result.recommendations[0].priority, "high");
    assert.equal(result.recommendations[0].sourceRequirementId, "REQ-003");
    assert.equal(
      result.recommendations[0].text,
      "Where should the application be hosted?"
    );
  });

  it("classifies project with unclear requirements as NEEDS_CLARIFICATION even when client_questions is empty", () => {
    const analysis = makeBaseAnalysis({
      original_request:
        "Build a web app with user login, a fast project dashboard.",
      requirements: [
        {
          id: "REQ-001",
          category: "Functional",
          statement: "Provide user login.",
          status: "confirmed",
          evidence_quote: "user login",
          explanation: "Explicitly requested.",
          client_question: null,
        },
        {
          id: "REQ-002",
          category: "Performance",
          statement: "Provide a fast project dashboard.",
          status: "unclear",
          evidence_quote: "fast project dashboard",
          explanation: "Response-time target is unspecified.",
          client_question: "What page-load time target should the dashboard meet?",
        },
      ],
      client_questions: [],
    });

    const result = evaluateProjectReadiness(analysis);
    assert.equal(result.status, "NEEDS_CLARIFICATION");
    assert.equal(result.counts.confirmed, 1);
    assert.equal(result.counts.unclear, 1);
    assert.equal(result.recommendations[0].source, "unclear");
    assert.equal(result.recommendations[0].sourceRequirementId, "REQ-002");
  });

  it("does not mark project READY when only ambiguity flags are present", () => {
    const analysis = makeBaseAnalysis({
      original_request:
        "Build a modern web app with user login and a project dashboard.",
      ambiguity_flags: [
        {
          term: "modern",
          evidence_quote: "modern",
          why_unclear: "Subjective design descriptor.",
          clarification_needed: "Share 2–3 visual references for the style.",
        },
      ],
      client_questions: [],
    });

    const result = evaluateProjectReadiness(analysis);
    assert.equal(result.status, "NEEDS_CLARIFICATION");
    assert.equal(result.counts.ambiguityFlags, 1);
    assert.equal(result.recommendations.length, 1);
    assert.equal(result.recommendations[0].source, "ambiguity");
  });

  it("classifies malformed or incomplete analysis payloads as INCOMPLETE", () => {
    // Missing required arrays
    const missingArrays = evaluateProjectReadiness({
      original_request: "Build an app",
    });
    assert.equal(missingArrays.status, "INCOMPLETE");
    assert.ok(missingArrays.invalidIssues.length > 0);

    // Zero requirements extracted
    const emptyReqs = evaluateProjectReadiness(
      makeBaseAnalysis({ requirements: [] })
    );
    assert.equal(emptyReqs.status, "INCOMPLETE");
    assert.ok(emptyReqs.invalidIssues.length > 0);

    // Zero confirmed requirements
    const noConfirmed = evaluateProjectReadiness(
      makeBaseAnalysis({
        requirements: [
          {
            id: "REQ-001",
            category: "Functional",
            statement: "Provide fast login.",
            status: "unclear",
            evidence_quote: "user login",
            explanation: "Speed unspecified.",
            client_question: "What login latency is required?",
          },
        ],
      })
    );
    assert.equal(noConfirmed.status, "INCOMPLETE");
    assert.ok(noConfirmed.invalidIssues.length > 0);

    // Confirmed requirement missing evidence_quote
    const missingQuote = evaluateProjectReadiness(
      makeBaseAnalysis({
        requirements: [
          {
            id: "REQ-001",
            category: "Functional",
            statement: "Provide user login.",
            status: "confirmed",
            evidence_quote: null,
            explanation: "Explicitly requested.",
            client_question: null,
          },
        ],
      })
    );
    assert.equal(missingQuote.status, "INCOMPLETE");
    assert.ok(
      missingQuote.invalidIssues.some((msg) => msg.includes("source quote"))
    );

    // Non-verbatim / fabricated evidence_quote
    const fabricatedQuote = evaluateProjectReadiness(
      makeBaseAnalysis({
        requirements: [
          {
            id: "REQ-001",
            category: "Functional",
            statement: "Enable OAuth login.",
            status: "confirmed",
            evidence_quote: "OAuth SSO integration",
            explanation: "Claimed.",
            client_question: null,
          },
        ],
      })
    );
    assert.equal(fabricatedQuote.status, "INCOMPLETE");
    assert.ok(
      fabricatedQuote.invalidIssues.some((msg) => msg.includes("not found"))
    );
  });

  it("deduplicates recommendations case/punctuation-insensitively and sorts by priority", () => {
    const analysis = makeBaseAnalysis({
      unresolved_decisions: [
        {
          decision: "Data retention",
          why_it_matters: "Affects storage cost and compliance.",
          suggested_question: "How long should project records be retained?",
          priority: "low",
        },
        {
          decision: "User roles",
          why_it_matters: "Controls access permissions.",
          suggested_question: "Which user roles are required",
          priority: "high",
        },
      ],
      client_questions: [
        {
          id: "Q-001",
          question: "which user roles are required?",
          reason: "Controls access permissions.",
          priority: "high",
        },
        {
          id: "Q-002",
          question: "Is there a target launch date?",
          reason: "Affects delivery planning.",
          priority: "medium",
        },
      ],
    });

    const result = evaluateProjectReadiness(analysis);
    assert.equal(result.status, "NEEDS_CLARIFICATION");
    assert.equal(result.recommendations.length, 3);
    assert.deepEqual(
      result.recommendations.map((r) => r.priority),
      ["high", "medium", "low"]
    );
    assert.equal(
      result.recommendations[0].text,
      "Which user roles are required"
    );
  });

  it("updates readiness cleanly when a new analysis replaces a previous one", () => {
    const incompleteAnalysis = makeBaseAnalysis({
      requirements: [
        ...makeBaseAnalysis().requirements,
        {
          id: "REQ-003",
          category: "Scope",
          statement: "Define supported export formats.",
          status: "missing",
          evidence_quote: null,
          explanation: "Not specified.",
          client_question: "Which export formats are needed?",
        },
      ],
    });

    const first = evaluateProjectReadiness(incompleteAnalysis);
    assert.equal(first.status, "INCOMPLETE");
    assert.equal(first.counts.missing, 1);

    const second = evaluateProjectReadiness(makeBaseAnalysis());
    assert.equal(second.status, "READY");
    assert.equal(second.counts.missing, 0);
    assert.equal(second.recommendations.length, 0);
  });
});
