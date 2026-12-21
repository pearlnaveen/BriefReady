import { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  ArrowRight,
  Check,
  CheckCircle2,
  ClipboardList,
  Copy,
  Download,
  FileText,
  HelpCircle,
  LoaderCircle,
  MessageSquareText,
  Quote,
  RotateCcw,
  ShieldCheck,
  Sparkles,
  Undo2,
  WandSparkles,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import {
  MAX_REQUEST_CHARS,
  MIN_REQUEST_CHARS,
  analyseRequest,
  checkHealth,
  downloadBriefPdf,
} from "./api";
import {
  findQuestionContext,
  formatChecklistMarkdown,
  formatFullBriefMarkdown,
  formatQuestionsMarkdown,
  isBriefModified,
} from "./formatters";
import type {
  AnalysisResponse,
  BriefDraft,
  ChecklistItem,
  ClientQuestion,
  Status,
} from "./types";

const SAMPLE =
  "Build a modern e-commerce website quickly with payment integration. Customers should be able to browse products and place orders. The admin should manage the store.";

type Tab = "analysis" | "brief" | "checklist" | "questions";
type StatusFilter = "all" | Status;
type ApiHealth = "checking" | "online" | "offline";

const EMPTY_BRIEF: BriefDraft = {
  project_title: "",
  objective: "",
  scope_summary: "",
  confirmed_scope: [],
  unresolved_fields: [],
  assumptions: [],
};

function cloneBrief(source: BriefDraft): BriefDraft {
  return {
    project_title: source.project_title,
    objective: source.objective,
    scope_summary: source.scope_summary,
    confirmed_scope: [...source.confirmed_scope],
    unresolved_fields: [...source.unresolved_fields],
    assumptions: [...source.assumptions],
  };
}

function Pill({ status }: { status: Status }) {
  return <span className={`pill ${status}`}>{status}</span>;
}

export default function App() {
  const [request, setRequest] = useState("");
  const [result, setResult] = useState<AnalysisResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [tab, setTab] = useState<Tab>("analysis");
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const [highlightedReqId, setHighlightedReqId] = useState<string | null>(null);
  const [copied, setCopied] = useState("");
  const [downloadingPdf, setDownloadingPdf] = useState(false);
  const [apiHealth, setApiHealth] = useState<ApiHealth>("checking");

  const [brief, setBrief] = useState<BriefDraft>(EMPTY_BRIEF);
  const [checklist, setChecklist] = useState<ChecklistItem[]>([]);
  const [completedIds, setCompletedIds] = useState<Record<string, boolean>>({});
  const [questions, setQuestions] = useState<ClientQuestion[]>([]);

  const inFlightRef = useRef(false);

  useEffect(() => {
    let active = true;
    checkHealth()
      .then(() => {
        if (active) setApiHealth("online");
      })
      .catch(() => {
        if (active) setApiHealth("offline");
      });
    return () => {
      active = false;
    };
  }, []);

  const counts = useMemo(
    () => ({
      all: result?.requirements.length ?? 0,
      confirmed:
        result?.requirements.filter((r) => r.status === "confirmed").length ??
        0,
      unclear:
        result?.requirements.filter((r) => r.status === "unclear").length ?? 0,
      missing:
        result?.requirements.filter((r) => r.status === "missing").length ?? 0,
    }),
    [result]
  );

  const filteredRequirements = useMemo(() => {
    if (!result) return [];
    if (statusFilter === "all") return result.requirements;
    return result.requirements.filter((r) => r.status === statusFilter);
  }, [result, statusFilter]);

  const completedCount = useMemo(
    () => checklist.filter((item) => completedIds[item.id]).length,
    [checklist, completedIds]
  );

  const briefEdited = useMemo(
    () => (result ? isBriefModified(brief, result.brief) : false),
    [brief, result]
  );

  const trimmedLength = request.trim().length;
  const canSubmit =
    !loading &&
    trimmedLength >= MIN_REQUEST_CHARS &&
    trimmedLength <= MAX_REQUEST_CHARS;

  async function runAnalysis() {
    if (inFlightRef.current) return;

    const trimmed = request.trim();
    if (trimmed.length < MIN_REQUEST_CHARS) {
      setError(
        `Paste a project request with at least ${MIN_REQUEST_CHARS} characters.`
      );
      return;
    }
    if (trimmed.length > MAX_REQUEST_CHARS) {
      setError(
        `Project request exceeds the ${MAX_REQUEST_CHARS.toLocaleString()} character limit.`
      );
      return;
    }

    inFlightRef.current = true;
    setLoading(true);
    setError("");
    setResult(null);
    setHighlightedReqId(null);

    try {
      const data = await analyseRequest(trimmed);
      setApiHealth("online");
      setResult(data);
      setBrief(cloneBrief(data.brief));
      setChecklist(data.deliverables_checklist.map((item) => ({ ...item })));
      setCompletedIds({});
      setQuestions(data.client_questions.map((q) => ({ ...q })));
      setStatusFilter("all");
      setTab("analysis");
      window.setTimeout(() => {
        document
          .getElementById("results")
          ?.scrollIntoView({ behavior: "smooth" });
      }, 60);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Analysis failed. Please retry."
      );
    } finally {
      inFlightRef.current = false;
      setLoading(false);
    }
  }

  async function copy(label: string, text: string) {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(label);
      window.setTimeout(() => setCopied(""), 1800);
    } catch {
      setError(
        "Clipboard permission was blocked. Select and copy the text manually."
      );
    }
  }

  async function handleDownloadPdf() {
    if (!result || downloadingPdf) return;
    setDownloadingPdf(true);
    setError("");
    try {
      const completedChecklistIds = checklist
        .filter((item) => Boolean(completedIds[item.id]))
        .map((item) => item.id);

      await downloadBriefPdf({
        original_request: result.original_request,
        brief,
        requirements: result.requirements,
        ambiguity_flags: result.ambiguity_flags,
        unresolved_decisions: result.unresolved_decisions,
        deliverables_checklist: checklist,
        completed_checklist_ids: completedChecklistIds,
        client_questions: questions,
        analysis_note: result.analysis_note,
        edited: briefEdited,
      });
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "Could not download the PDF. Please try again."
      );
    } finally {
      setDownloadingPdf(false);
    }
  }

  function resetBriefToAiDraft() {
    if (!result) return;
    setBrief(cloneBrief(result.brief));
  }

  function resetWorkspace() {
    setResult(null);
    setError("");
    setHighlightedReqId(null);
    setStatusFilter("all");
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  function jumpToRequirement(reqId: string) {
    setTab("analysis");
    setStatusFilter("all");
    setHighlightedReqId(reqId);
    window.setTimeout(() => {
      document
        .getElementById(`req-${reqId}`)
        ?.scrollIntoView({ behavior: "smooth", block: "center" });
    }, 60);
    window.setTimeout(() => setHighlightedReqId(null), 2400);
  }

  const getFullBrief = () =>
    result
      ? formatFullBriefMarkdown(
          brief,
          checklist,
          completedIds,
          questions,
          result,
          briefEdited
        )
      : "";

  const tabs: Array<[Tab, string, LucideIcon]> = [
    ["analysis", "Requirement review", ShieldCheck],
    ["brief", "Draft brief", FileText],
    ["checklist", "Deliverables", ClipboardList],
    ["questions", "Client questions", MessageSquareText],
  ];

  const healthLabel =
    apiHealth === "online"
      ? "API online"
      : apiHealth === "offline"
      ? "API offline"
      : "Checking API…";

  return (
    <div className="app">
      <header className="topbar">
        <a className="brand" href="#">
          <span className="brand-icon">
            <WandSparkles size={18} />
          </span>
          brief<span>ready</span>
        </a>
        <div className="top-right">
          <span className={`health-badge ${apiHealth}`} title={healthLabel}>
            <i />
            {healthLabel}
          </span>
          <span className="workspace-label">Requirement clarity workspace</span>
          <b>BR</b>
        </div>
      </header>

      <main className="wrap">
        <section className="hero">
          <div>
            <div className="eyebrow">
              <Sparkles size={13} /> FROM REQUEST TO CLARITY
            </div>
            <h1>
              Start with the ask.
              <br />
              <em>Leave with clarity.</em>
            </h1>
            <p>
              Turn an informal project request into an evidence-backed brief.
              Know what is confirmed, what is unclear, and what still needs a
              decision.
            </p>
            <div className="proof">
              <span>
                <ShieldCheck size={15} /> Evidence-linked
              </span>
              <span>
                <CheckCircle2 size={15} /> Human-reviewed
              </span>
              <span>
                <ClipboardList size={15} /> Scope-aware
              </span>
            </div>
          </div>

          <div className="hero-visual" aria-hidden="true">
            <div className="orbit" />
            <div className="mock-card">
              <div className="mock-head">
                <FileText size={15} /> Project request <span>•••</span>
              </div>
              <div className="mock-line w90" />
              <div className="mock-line w70" />
              <div className="mock-line w48" />
              <div className="mock-pills">
                <b>Confirmed</b>
                <b>Unclear</b>
                <b>Missing</b>
              </div>
            </div>
            <div className="mock-note">
              <Sparkles size={14} /> Clarity, not assumptions
            </div>
          </div>
        </section>

        <section className="grid">
          <div className="panel input-panel">
            <div className="panel-head">
              <div>
                <small>STEP 01</small>
                <h2>Paste the project request</h2>
              </div>
              <FileText className="head-icon" />
            </div>
            <p className="muted">
              Use the exact wording from the client. BriefReady preserves it as
              the source of truth.
            </p>
            <textarea
              className="request"
              value={request}
              onChange={(e) => {
                setRequest(e.target.value);
                if (error) setError("");
              }}
              onKeyDown={(e) => {
                if ((e.ctrlKey || e.metaKey) && e.key === "Enter" && canSubmit) {
                  void runAnalysis();
                }
              }}
              maxLength={MAX_REQUEST_CHARS}
              disabled={loading}
              aria-label="Project request text"
              placeholder="Example: Build a modern e-commerce website quickly with payment integration..."
            />
            <div className="input-meta">
              <span>
                {request.length.toLocaleString()} /{" "}
                {MAX_REQUEST_CHARS.toLocaleString()} characters
                {trimmedLength > 0 && trimmedLength < MIN_REQUEST_CHARS && (
                  <em className="char-hint">
                    {" "}
                    (need {MIN_REQUEST_CHARS - trimmedLength} more)
                  </em>
                )}
              </span>
              <button
                type="button"
                disabled={loading}
                onClick={() => {
                  setRequest(SAMPLE);
                  setError("");
                }}
              >
                Use sample request ↗
              </button>
            </div>

            {error && (
              <div className="error" role="alert">
                <AlertCircle size={16} />
                <span>{error}</span>
              </div>
            )}

            <button
              type="button"
              className="primary"
              disabled={!canSubmit}
              onClick={() => void runAnalysis()}
            >
              {loading ? (
                <>
                  <LoaderCircle className="spin" size={17} /> Analysing
                  request…
                </>
              ) : (
                <>
                  <Sparkles size={16} /> Analyse request{" "}
                  <ArrowRight size={16} />
                </>
              )}
            </button>

            {loading && (
              <div className="loading-note" role="status">
                Extracting verbatim evidence spans, classifying requirements via
                Ollama, and validating every quote…
              </div>
            )}

            <div className="privacy">
              <ShieldCheck size={14} /> Avoid pasting confidential client
              information without permission.
            </div>
          </div>

          <aside className="how">
            <small>HOW IT WORKS</small>
            <h3>Clarity before commitment.</h3>
            {[
              [
                "01",
                "Extract what is said",
                "Python captures exact source phrases and offsets before classification.",
              ],
              [
                "02",
                "Expose what is uncertain",
                "Flag vague wording and decisions the request does not settle.",
              ],
              [
                "03",
                "Prepare the next conversation",
                "Draft an editable brief, traceable checklist, and prioritised questions.",
              ],
            ].map(([num, title, desc]) => (
              <div className="how-row" key={num}>
                <b>{num}</b>
                <div>
                  <strong>{title}</strong>
                  <p>{desc}</p>
                </div>
              </div>
            ))}
            <div className="how-foot">
              <HelpCircle size={15} /> AI suggestions are drafts. You stay in
              control.
            </div>
          </aside>
        </section>

        {result && (
          <section id="results" className="results">
            <div className="result-title">
              <div>
                <small>STEP 02 · YOUR REVIEW</small>
                <h2>Your brief, before the build.</h2>
                <p>
                  Review the evidence, resolve uncertainty, and edit outputs
                  before sharing.
                </p>
              </div>
              <button
                type="button"
                className="secondary"
                onClick={resetWorkspace}
              >
                <RotateCcw size={14} /> New request
              </button>
            </div>

            <div className="summary">
              <div>
                <Quote size={16} />
                <section>
                  <b>Original request preserved (immutable)</b>
                  <p>{result.original_request}</p>
                </section>
              </div>
              <div className="counts">
                <span>
                  <b>{counts.confirmed}</b>Confirmed
                </span>
                <span>
                  <b>{counts.unclear}</b>Unclear
                </span>
                <span>
                  <b>{counts.missing}</b>Missing
                </span>
              </div>
            </div>

            <nav className="tabs" aria-label="Analysis views">
              {tabs.map(([id, label, Icon]) => (
                <button
                  type="button"
                  key={id}
                  className={tab === id ? "active" : ""}
                  onClick={() => setTab(id)}
                >
                  <Icon size={15} />
                  {label}
                  {id === "checklist" && <i>{checklist.length}</i>}
                  {id === "questions" && <i>{questions.length}</i>}
                </button>
              ))}
            </nav>

            {tab === "analysis" && (
              <div className="analysis-grid">
                <div>
                  <div className="section-head-row">
                    <div>
                      <h3>Requirement review</h3>
                      <p className="sub">
                        Each confirmed or unclear item is linked to its exact
                        source quote.
                      </p>
                    </div>
                    <div className="filter-pills" role="group" aria-label="Filter requirements by status">
                      {(["all", "confirmed", "unclear", "missing"] as StatusFilter[]).map(
                        (f) => (
                          <button
                            type="button"
                            key={f}
                            className={`filter-pill ${statusFilter === f ? "active" : ""}`}
                            onClick={() => setStatusFilter(f)}
                          >
                            {f} ({counts[f]})
                          </button>
                        )
                      )}
                    </div>
                  </div>

                  {filteredRequirements.length ? (
                    filteredRequirements.map((item) => (
                      <article
                        id={`req-${item.id}`}
                        className={`req-card ${highlightedReqId === item.id ? "highlighted" : ""}`}
                        key={item.id}
                      >
                        <div className="req-top">
                          <div className="req-meta">
                            <span className="req-id">{item.id}</span>
                            <small>{item.category}</small>
                          </div>
                          <Pill status={item.status} />
                        </div>
                        <h4>{item.statement}</h4>
                        <p>{item.explanation}</p>
                        {item.evidence_quote ? (
                          <blockquote>
                            <Quote size={13} /> “{item.evidence_quote}”
                          </blockquote>
                        ) : (
                          <div className="missing-cue">
                            No source quote — unspecified in the original
                            request.
                          </div>
                        )}
                        {item.client_question && (
                          <div className="req-question">
                            <HelpCircle size={13} />
                            <span>{item.client_question}</span>
                          </div>
                        )}
                      </article>
                    ))
                  ) : (
                    <div className="empty-state">
                      No {statusFilter === "all" ? "" : `${statusFilter} `}
                      requirements found.
                    </div>
                  )}
                </div>

                <div className="side-stack">
                  <section className="side-card">
                    <h3>
                      <AlertCircle size={16} /> Vague wording (
                      {result.ambiguity_flags.length})
                    </h3>
                    {result.ambiguity_flags.length ? (
                      result.ambiguity_flags.map((flag, idx) => (
                        <div className="side-item" key={`${flag.term}-${idx}`}>
                          <b>“{flag.term}”</b>
                          <p>{flag.why_unclear}</p>
                          <div className="side-quote">
                            <Quote size={11} /> “{flag.evidence_quote}”
                          </div>
                          <small>Ask: {flag.clarification_needed}</small>
                        </div>
                      ))
                    ) : (
                      <p className="sub">No specific vague terms were flagged.</p>
                    )}
                  </section>

                  <section className="side-card">
                    <h3>
                      <HelpCircle size={16} /> Decisions still missing (
                      {result.unresolved_decisions.length})
                    </h3>
                    {result.unresolved_decisions.length ? (
                      result.unresolved_decisions.map((dec, idx) => (
                        <div className="side-item" key={`${dec.decision}-${idx}`}>
                          <div className="side-item-head">
                            <b>{dec.decision}</b>
                            <span className={`priority ${dec.priority}`}>
                              {dec.priority}
                            </span>
                          </div>
                          <p>{dec.why_it_matters}</p>
                          <small>Ask: {dec.suggested_question}</small>
                        </div>
                      ))
                    ) : (
                      <p className="sub">
                        No additional unresolved decisions were identified.
                      </p>
                    )}
                  </section>
                </div>
              </div>
            )}

            {tab === "brief" && (
              <section className="editor">
                <div className="editor-head">
                  <div>
                    <div className="title-with-badge">
                      <h3>Draft project brief</h3>
                      <span
                        className={`origin-badge ${briefEdited ? "edited" : "ai"}`}
                      >
                        {briefEdited ? "Edited by you" : "AI-generated draft"}
                      </span>
                    </div>
                    <p>
                      Edits update this exportable brief only — the original
                      analysis and evidence quotes stay unchanged.
                    </p>
                  </div>
                  <div className="head-actions">
                    {briefEdited && (
                      <button
                        type="button"
                        className="secondary"
                        onClick={resetBriefToAiDraft}
                      >
                        <Undo2 size={14} /> Reset to AI draft
                      </button>
                    )}
                    <button
                      type="button"
                      className="copy"
                      disabled={downloadingPdf}
                      onClick={() => void handleDownloadPdf()}
                    >
                      {downloadingPdf ? (
                        <LoaderCircle className="spin" size={14} />
                      ) : (
                        <Download size={14} />
                      )}{" "}
                      {downloadingPdf ? "Generating PDF…" : "Download PDF"}
                    </button>
                    <button
                      type="button"
                      className="copy"
                      onClick={() => void copy("brief", getFullBrief())}
                    >
                      {copied === "brief" ? (
                        <Check size={14} />
                      ) : (
                        <Copy size={14} />
                      )}{" "}
                      {copied === "brief" ? "Copied" : "Copy full brief"}
                    </button>
                  </div>
                </div>

                <label>
                  Project title
                  <input
                    value={brief.project_title}
                    onChange={(e) =>
                      setBrief({ ...brief, project_title: e.target.value })
                    }
                  />
                </label>
                <label>
                  Objective
                  <textarea
                    rows={2}
                    value={brief.objective}
                    onChange={(e) =>
                      setBrief({ ...brief, objective: e.target.value })
                    }
                  />
                </label>
                <label>
                  Scope summary
                  <textarea
                    rows={3}
                    value={brief.scope_summary}
                    onChange={(e) =>
                      setBrief({ ...brief, scope_summary: e.target.value })
                    }
                  />
                </label>

                <div className="edit-cols">
                  <div>
                    <label>Confirmed scope (AI-verified confirmed items)</label>
                    {brief.confirmed_scope.length ? (
                      brief.confirmed_scope.map((item, i) => (
                        <textarea
                          className="list-edit"
                          rows={2}
                          key={`confirmed-${i}`}
                          value={item}
                          onChange={(e) =>
                            setBrief({
                              ...brief,
                              confirmed_scope: brief.confirmed_scope.map(
                                (v, j) => (i === j ? e.target.value : v)
                              ),
                            })
                          }
                        />
                      ))
                    ) : (
                      <div className="empty-state">
                        No confirmed scope items were extracted.
                      </div>
                    )}
                  </div>
                  <div>
                    <label>To be confirmed</label>
                    {brief.unresolved_fields.length ? (
                      brief.unresolved_fields.map((item, i) => (
                        <textarea
                          className="list-edit tbc"
                          rows={2}
                          key={`tbc-${i}`}
                          value={item}
                          onChange={(e) =>
                            setBrief({
                              ...brief,
                              unresolved_fields: brief.unresolved_fields.map(
                                (v, j) => (i === j ? e.target.value : v)
                              ),
                            })
                          }
                        />
                      ))
                    ) : (
                      <div className="empty-state">
                        No unresolved fields remaining.
                      </div>
                    )}
                  </div>
                </div>

                <div className="assumptions-block">
                  <label>Assumptions</label>
                  {brief.assumptions.length ? (
                    brief.assumptions.map((item, i) => (
                      <textarea
                        className="list-edit"
                        rows={2}
                        key={`assumption-${i}`}
                        value={item}
                        onChange={(e) =>
                          setBrief({
                            ...brief,
                            assumptions: brief.assumptions.map((v, j) =>
                              i === j ? e.target.value : v
                            ),
                          })
                        }
                      />
                    ))
                  ) : (
                    <div className="empty-state">
                      No assumptions recorded (BriefReady avoids inventing
                      client commitments).
                    </div>
                  )}
                </div>
              </section>
            )}

            {tab === "checklist" && (
              <section className="editor">
                <div className="editor-head">
                  <div>
                    <h3>Deliverables checklist</h3>
                    <p>
                      {completedCount} of {checklist.length} completed · Export
                      uses standard Markdown <code>[x]</code> / <code>[ ]</code>
                    </p>
                  </div>
                  <button
                    type="button"
                    className="copy"
                    onClick={() =>
                      void copy(
                        "checklist",
                        formatChecklistMarkdown(checklist, completedIds)
                      )
                    }
                  >
                    {copied === "checklist" ? (
                      <Check size={14} />
                    ) : (
                      <Copy size={14} />
                    )}{" "}
                    {copied === "checklist" ? "Copied" : "Copy checklist"}
                  </button>
                </div>

                {checklist.length ? (
                  checklist.map((item, idx) => {
                    const isDone = Boolean(completedIds[item.id]);
                    return (
                      <div
                        className={`check-row ${isDone ? "done" : ""}`}
                        key={item.id}
                      >
                        <input
                          type="checkbox"
                          checked={isDone}
                          aria-label={`Mark ${item.item} complete`}
                          onChange={(e) =>
                            setCompletedIds({
                              ...completedIds,
                              [item.id]: e.target.checked,
                            })
                          }
                        />
                        <div className="check-body">
                          <div className="check-meta">
                            <span className="req-id">{item.id}</span>
                            <span className={`check-status ${item.status}`}>
                              {item.status === "ready"
                                ? "Ready (confirmed)"
                                : "To confirm"}
                            </span>
                            {item.source_requirement_id && (
                              <button
                                type="button"
                                className="trace-link"
                                onClick={() =>
                                  jumpToRequirement(item.source_requirement_id!)
                                }
                              >
                                Source: {item.source_requirement_id}
                              </button>
                            )}
                          </div>
                          <input
                            value={item.item}
                            onChange={(e) =>
                              setChecklist(
                                checklist.map((v, j) =>
                                  idx === j ? { ...v, item: e.target.value } : v
                                )
                              )
                            }
                          />
                          <textarea
                            rows={2}
                            value={item.detail}
                            onChange={(e) =>
                              setChecklist(
                                checklist.map((v, j) =>
                                  idx === j
                                    ? { ...v, detail: e.target.value }
                                    : v
                                )
                              )
                            }
                          />
                        </div>
                      </div>
                    );
                  })
                ) : (
                  <div className="empty-state">
                    No checklist items were generated.
                  </div>
                )}
              </section>
            )}

            {tab === "questions" && (
              <section className="editor">
                <div className="editor-head">
                  <div>
                    <h3>Questions for the client</h3>
                    <p>
                      Prioritised questions with linked evidence or ambiguity
                      context.
                    </p>
                  </div>
                  <button
                    type="button"
                    className="copy"
                    onClick={() =>
                      void copy(
                        "questions",
                        formatQuestionsMarkdown(questions, result)
                      )
                    }
                  >
                    {copied === "questions" ? (
                      <Check size={14} />
                    ) : (
                      <Copy size={14} />
                    )}{" "}
                    {copied === "questions" ? "Copied" : "Copy questions"}
                  </button>
                </div>

                {questions.length ? (
                  questions.map((q, idx) => {
                    const context = findQuestionContext(q, result);
                    return (
                      <div className="question-row" key={q.id}>
                        <div className="question-head">
                          <div>
                            <span className={`priority ${q.priority}`}>
                              {q.priority} priority
                            </span>
                            <span className="req-id">{q.id}</span>
                          </div>
                          <button
                            type="button"
                            className="mini-copy"
                            onClick={() =>
                              void copy(q.id, `[${q.priority.toUpperCase()}] ${q.question}`)
                            }
                          >
                            {copied === q.id ? (
                              <Check size={12} />
                            ) : (
                              <Copy size={12} />
                            )}{" "}
                            {copied === q.id ? "Copied" : "Copy"}
                          </button>
                        </div>
                        <textarea
                          rows={2}
                          value={q.question}
                          onChange={(e) =>
                            setQuestions(
                              questions.map((v, j) =>
                                idx === j ? { ...v, question: e.target.value } : v
                              )
                            )
                          }
                        />
                        <p>{q.reason}</p>
                        {context && (
                          <div className="question-context">
                            <strong>{context.label}</strong>
                            {context.quote && <span>“{context.quote}”</span>}
                          </div>
                        )}
                      </div>
                    );
                  })
                ) : (
                  <div className="empty-state">
                    No clarification questions were generated.
                  </div>
                )}
              </section>
            )}

            <div className="result-footer">
              <span>
                <ShieldCheck size={15} /> {result.analysis_note}
              </span>
              <div className="head-actions">
                <button
                  type="button"
                  className="secondary"
                  disabled={downloadingPdf}
                  onClick={() => void handleDownloadPdf()}
                >
                  {downloadingPdf ? (
                    <LoaderCircle className="spin" size={14} />
                  ) : (
                    <Download size={14} />
                  )}{" "}
                  {downloadingPdf ? "Generating PDF…" : "Download PDF"}
                </button>
                <button
                  type="button"
                  className="primary small"
                  onClick={() => void copy("all", getFullBrief())}
                >
                  {copied === "all" ? <Check size={14} /> : <Copy size={14} />}{" "}
                  {copied === "all" ? "Copied" : "Copy complete brief"}
                </button>
              </div>
            </div>
          </section>
        )}

        <footer>
          © 2026 BriefReady · Team cosmic{" "}
          <span>Clear scope starts with clear questions.</span>
        </footer>
      </main>
    </div>
  );
}
