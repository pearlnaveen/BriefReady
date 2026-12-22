import assert from "node:assert/strict";
import { afterEach, describe, it } from "node:test";
import {
  MAX_REQUEST_CHARS,
  analyseRequest,
  downloadBriefPdf,
  parseApiErrorDetail,
} from "./api.ts";

const originalFetch = globalThis.fetch;
const originalWindow = globalThis.window;
const originalDocument = globalThis.document;

afterEach(() => {
  globalThis.fetch = originalFetch;
  if (originalWindow === undefined) {
    delete globalThis.window;
  } else {
    globalThis.window = originalWindow;
  }
  if (originalDocument === undefined) {
    delete globalThis.document;
  } else {
    globalThis.document = originalDocument;
  }
});

function installWindowTimers() {
  const scheduled = [];
  let revoked = 0;
  globalThis.window = {
    setTimeout: (fn, ms) => {
      scheduled.push({ fn, ms });
      return scheduled.length;
    },
    clearTimeout: () => {},
    URL: {
      createObjectURL: () => "blob:mock-pdf-url",
      revokeObjectURL: () => {
        revoked += 1;
      },
    },
  };
  return {
    flush: () => {
      for (const item of scheduled) item.fn();
    },
    getRevokedCount: () => revoked,
  };
}

describe("parseApiErrorDetail", () => {
  it("extracts string detail messages cleanly", () => {
    assert.equal(
      parseApiErrorDetail({ detail: "  Too many analysis requests.  " }),
      "Too many analysis requests."
    );
  });

  it("joins FastAPI HTTP 422 detail arrays safely", () => {
    assert.equal(
      parseApiErrorDetail({
        detail: [
          { msg: "String should have at least 12 characters", loc: ["body", "request_text"] },
          { msg: "Field required", loc: ["body", "brief"] },
        ],
      }),
      "String should have at least 12 characters Field required"
    );
  });

  it("returns fallback for null, malformed, or empty error payloads", () => {
    assert.equal(parseApiErrorDetail(null, "Fallback msg"), "Fallback msg");
    assert.equal(parseApiErrorDetail({}, "Fallback msg"), "Fallback msg");
    assert.equal(parseApiErrorDetail({ detail: [] }, "Fallback msg"), "Fallback msg");
    assert.equal(parseApiErrorDetail({ detail: "   " }, "Fallback msg"), "Fallback msg");
  });
});

describe("analyseRequest error & timeout handling", () => {
  it("rejects too-short and oversized requests locally before calling fetch", async () => {
    let called = false;
    globalThis.fetch = async () => {
      called = true;
      throw new Error("should not be called");
    };

    await assert.rejects(
      () => analyseRequest("short"),
      /at least 12 characters/i
    );
    await assert.rejects(
      () => analyseRequest("a".repeat(MAX_REQUEST_CHARS + 1)),
      /character limit/i
    );
    assert.equal(called, false);
  });

  it("returns a provider-neutral message when aborted by timeout", async () => {
    installWindowTimers();
    globalThis.fetch = async () => {
      throw new DOMException("Aborted", "AbortError");
    };

    await assert.rejects(
      () => analyseRequest("Build a modern portfolio website with contact form."),
      /The analysis request timed out\. Please retry in a moment\./
    );
  });

  it("surfaces backend HTTP 429/422 detail cleanly", async () => {
    installWindowTimers();
    globalThis.fetch = async () =>
      new Response(
        JSON.stringify({ detail: "Too many analysis requests. Please wait a moment and try again." }),
        { status: 429, headers: { "Content-Type": "application/json" } }
      );

    await assert.rejects(
      () => analyseRequest("Build a modern portfolio website with contact form."),
      /Too many analysis requests/
    );
  });
});

describe("downloadBriefPdf", () => {
  const samplePdfPayload = {
    original_request: "Build a booking website for a clinic.",
    brief: {
      project_title: "Clinic Booking App",
      objective: "Let patients book visits.",
      scope_summary: "Online booking for patients.",
      confirmed_scope: ["Book visits"],
      unresolved_fields: [],
      assumptions: [],
    },
    requirements: [],
    ambiguity_flags: [],
    unresolved_decisions: [],
    deliverables_checklist: [],
    completed_checklist_ids: [],
    client_questions: [],
    clarification_responses: [],
    analysis_note: "AI-generated draft.",
    edited: false,
  };

  it("downloads the PDF using the Content-Disposition filename header", async () => {
    const timers = installWindowTimers();
    let clicked = false;
    let downloadedName = "";
    const fakeLink = {
      href: "",
      download: "",
      click() {
        clicked = true;
        downloadedName = this.download;
      },
      remove() {},
    };
    globalThis.document = {
      createElement: () => fakeLink,
      body: { appendChild: () => {} },
    };

    globalThis.fetch = async () =>
      new Response(new Uint8Array([0x25, 0x50, 0x44, 0x46]), {
        status: 200,
        headers: {
          "Content-Type": "application/pdf",
          "Content-Disposition": 'attachment; filename="briefready-clinic-brief.pdf"',
        },
      });

    await downloadBriefPdf(samplePdfPayload);
    timers.flush();
    assert.equal(clicked, true);
    assert.equal(downloadedName, "briefready-clinic-brief.pdf");
    assert.equal(timers.getRevokedCount(), 1);
  });

  it("surfaces generic backend error on HTTP 500 without leaking internals", async () => {
    installWindowTimers();
    globalThis.fetch = async () =>
      new Response(
        JSON.stringify({ detail: "Failed to generate PDF brief. Please try again." }),
        { status: 500, headers: { "Content-Type": "application/json" } }
      );

    await assert.rejects(
      () => downloadBriefPdf(samplePdfPayload),
      /Failed to generate PDF brief/
    );
  });

  it("surfaces friendly timeout error when PDF export aborts", async () => {
    installWindowTimers();
    globalThis.fetch = async () => {
      throw new DOMException("Aborted", "AbortError");
    };

    await assert.rejects(
      () => downloadBriefPdf(samplePdfPayload),
      /PDF export timed out\. Please try again\./
    );
  });
});
