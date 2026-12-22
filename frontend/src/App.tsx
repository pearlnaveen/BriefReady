import { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  ArrowRight,
  Check,
  CheckCircle2,
  ClipboardList,
  Copy,
  Download,
  FileDown,
  FileText,
  GitCompare,
  HelpCircle,
  LoaderCircle,
  MessageSquareText,
  Moon,
  Plus,
  Quote,
  RotateCcw,
  ShieldCheck,
  Sparkles,
  Sun,
  Trash2,
  Undo2,
  X,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { BriefReadyLogo } from "./components/BriefReadyLogo";
import { BriefComparisonWorkspace } from "./components/BriefComparisonWorkspace";
import { ClarificationWorkspace } from "./components/ClarificationWorkspace";
import { ReadinessPanel } from "./components/ReadinessPanel";
import {
  cloneBriefDraft,
  compareBriefDrafts,
  createImmutableBriefSnapshot,
} from "./briefDiff";
import {
  buildDecisionItems,
  clearClarificationAnswer,
  computeAnalysisKey,
  getClarificationCounts,
  loadClarificationsForAnalysis,
  reopenClarificationDecision,
  resolveClarificationDecision,
  saveClarificationAnswer,
  saveClarificationsForAnalysis,
  type ClarificationMutationResult,
  type ClarificationRecords,
} from "./clarifications";
import { evaluateProjectReadiness } from "./readiness";
import {
  MAX_REQUEST_CHARS,
  MIN_REQUEST_CHARS,
  analyseRequest,
  checkHealth,
  downloadBriefPdf,
} from "./api";
import {
  createHealthCheckCoordinator,
  type ApiHealth,
  type HealthCheckCoordinator,
} from "./healthMonitor";
import {
  findQuestionContext,
  formatChecklistCompletion,
  formatChecklistMarkdown,
  formatChecklistSpecStatus,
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

const SAMPLES: Array<{ label: string; text: string }> = [
  {
    label: "E-commerce",
    text: "Build a modern e-commerce website quickly with payment integration. Customers should be able to browse products and place orders. The admin should manage the store.",
  },
  {
    label: "Portfolio",
    text: "Build a personal portfolio website with an About page and a Projects gallery.",
  },
  {
    label: "Healthcare",
    text: "Build a healthcare appointment booking system where patients can book doctor visits and clinics can manage schedules.",
  },
  {
    label: "Document portal",
    text: "Build a website where users can upload project documents and search their contents. The website should allow users to view matching documents.",
  },
];

type Theme = "light" | "dark";

function getInitialTheme(): Theme {
  if (typeof window === "undefined") return "light";
  try {
    const saved = window.localStorage.getItem("briefready-theme");
    if (saved === "light" || saved === "dark") return saved;
    return window.matchMedia("(prefers-color-scheme: dark)").matches
      ? "dark"
      : "light";
  } catch {
    return "light";
  }
}

function renderHighlightedRequest(source: string, quote: string | null) {
  if (!quote) return source;
  const idx = source.indexOf(quote);
  if (idx === -1) return source;
  return (
    <>
      {source.slice(0, idx)}
      <mark className="evidence-mark">{quote}</mark>
      {source.slice(idx + quote.length)}
    </>
  );
}

function downloadMarkdownFile(projectTitle: string, content: string) {
  const slug = projectTitle
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 60);
  const filename = `briefready-${slug || "project"}-brief.md`;
  const blob = new Blob([content], { type: "text/markdown;charset=utf-8" });
  const url = window.URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => window.URL.revokeObjectURL(url), 1000);
}

type Tab =
  | "analysis"
  | "clarifications"
  | "brief"
  | "compare"
  | "checklist"
  | "questions";
type StatusFilter = "all" | Status;

const EMPTY_BRIEF: BriefDraft = {
  project_title: "",
  objective: "",
  scope_summary: "",
  confirmed_scope: [],
  unresolved_fields: [],
  assumptions: [],
};

function Pill({ status }: { status: Status }) {
  return <span className={`pill ${status}`}>{status}</span>;
}

export default function App() {
  const [request, setRequest] = useState("");
  const [result, setResult] = useState<AnalysisResponse | null>(null);
  const [analysisVersion, setAnalysisVersion] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [tab, setTab] = useState<Tab>("analysis");
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const [highlightedReqId, setHighlightedReqId] = useState<string | null>(null);
  const [activeQuote, setActiveQuote] = useState<string | null>(null);
  const [copied, setCopied] = useState("");
  const [toast, setToast] = useState("");
  const [downloadingPdf, setDownloadingPdf] = useState(false);
  const [apiHealth, setApiHealth] = useState<ApiHealth>("checking");
  const [theme, setTheme] = useState<Theme>(getInitialTheme);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try {
      window.localStorage.setItem("briefready-theme", theme);
    } catch {
      // Ignore storage errors (e.g. private browsing).
    }
  }, [theme]);

  const showToast = (message: string) => {
    setToast(message);
    if (toastTimerRef.current !== null) {
      window.clearTimeout(toastTimerRef.current);
    }
    toastTimerRef.current = window.setTimeout(() => {
      setToast("");
      toastTimerRef.current = null;
    }, 2000);
  };

  const [originalBriefSnapshot, setOriginalBriefSnapshot] =
    useState<Readonly<BriefDraft> | null>(null);
  const [brief, setBrief] = useState<BriefDraft>(EMPTY_BRIEF);
  const [checklist, setChecklist] = useState<ChecklistItem[]>([]);
  const [completedIds, setCompletedIds] = useState<Record<string, boolean>>({});
  const [questions, setQuestions] = useState<ClientQuestion[]>([]);
  const [clarificationRecords, setClarificationRecords] =
    useState<ClarificationRecords>({});

  const inFlightRef = useRef(false);
  const toastTimerRef = useRef<number | null>(null);
  const copiedTimerRef = useRef<number | null>(null);
  const scrollTimerRef = useRef<number | null>(null);
  const highlightTimerRef = useRef<number | null>(null);
  const healthCoordinatorRef = useRef<HealthCheckCoordinator | null>(null);

  useEffect(() => {
    return () => {
      if (toastTimerRef.current !== null) {
        window.clearTimeout(toastTimerRef.current);
      }
      if (copiedTimerRef.current !== null) {
        window.clearTimeout(copiedTimerRef.current);
      }
      if (scrollTimerRef.current !== null) {
        window.clearTimeout(scrollTimerRef.current);
      }
      if (highlightTimerRef.current !== null) {
        window.clearTimeout(highlightTimerRef.current);
      }
    };
  }, []);

  useEffect(() => {
    const coordinator = createHealthCheckCoordinator(checkHealth, setApiHealth);
    healthCoordinatorRef.current = coordinator;
    void coordinator.start();
    return () => {
      coordinator.dispose();
      if (healthCoordinatorRef.current === coordinator) {
        healthCoordinatorRef.current = null;
      }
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
    () =>
      originalBriefSnapshot
        ? isBriefModified(brief, originalBriefSnapshot)
        : result
        ? isBriefModified(brief, result.brief)
        : false,
    [brief, originalBriefSnapshot, result]
  );

  const briefComparison = useMemo(
    () => compareBriefDrafts(originalBriefSnapshot, brief),
    [originalBriefSnapshot, brief]
  );

  const analysisKey = useMemo(
    () => (result ? computeAnalysisKey(result.original_request) : ""),
    [result]
  );

  const decisionItems = useMemo(
    () => buildDecisionItems(result, clarificationRecords),
    [result, clarificationRecords]
  );

  const clarificationCounts = useMemo(
    () => getClarificationCounts(decisionItems),
    [decisionItems]
  );

  const readiness = useMemo(
    () => evaluateProjectReadiness(result, clarificationRecords),
    [result, clarificationRecords]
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
    setActiveQuote(null);

    try {
      const data = await analyseRequest(trimmed);
      healthCoordinatorRef.current?.markOnline();
      const snapshot = createImmutableBriefSnapshot(data.brief);
      setResult(data);
      setAnalysisVersion((v) => v + 1);
      setOriginalBriefSnapshot(snapshot);
      setBrief(cloneBriefDraft(snapshot));
      setChecklist(data.deliverables_checklist.map((item) => ({ ...item })));
      setCompletedIds({});
      setQuestions(data.client_questions.map((q) => ({ ...q })));
      setClarificationRecords(
        loadClarificationsForAnalysis(computeAnalysisKey(data.original_request))
      );
      setStatusFilter("all");
      setTab("analysis");
      if (scrollTimerRef.current !== null) {
        window.clearTimeout(scrollTimerRef.current);
      }
      scrollTimerRef.current = window.setTimeout(() => {
        document
          .getElementById("results")
          ?.scrollIntoView({ behavior: "smooth" });
        scrollTimerRef.current = null;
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
      showToast("Copied to clipboard");
      if (copiedTimerRef.current !== null) {
        window.clearTimeout(copiedTimerRef.current);
      }
      copiedTimerRef.current = window.setTimeout(() => {
        setCopied("");
        copiedTimerRef.current = null;
      }, 1800);
    } catch {
      setError(
        "Clipboard permission was blocked. Select and copy the text manually."
      );
    }
  }

  function handleDownloadMarkdown() {
    if (!result) return;
    downloadMarkdownFile(brief.project_title, getFullBrief());
    showToast("Downloaded Markdown brief");
  }

  function toggleAllChecklist(done: boolean) {
    const next: Record<string, boolean> = {};
    for (const item of checklist) {
      next[item.id] = done;
    }
    setCompletedIds(next);
  }

  function addBriefListItem(
    field: "confirmed_scope" | "unresolved_fields" | "assumptions"
  ) {
    setBrief((prev) => ({
      ...prev,
      [field]: [...prev[field], ""],
    }));
  }

  function removeBriefListItem(
    field: "confirmed_scope" | "unresolved_fields" | "assumptions",
    index: number
  ) {
    setBrief((prev) => ({
      ...prev,
      [field]: prev[field].filter((_, j) => j !== index),
    }));
  }

  async function handleDownloadPdf() {
    if (!result || downloadingPdf) return;
    setDownloadingPdf(true);
    setError("");
    try {
      const completedChecklistIds = checklist
        .filter((item) => Boolean(completedIds[item.id]))
        .map((item) => item.id);

      const clarificationResponses = decisionItems
        .filter(
          (item) =>
            item.record.answer.trim().length > 0 ||
            item.record.status === "resolved"
        )
        .map((item) => ({
          decision_id: item.decisionId,
          question: item.suggestedQuestion,
          answer: item.record.answer,
          status:
            item.record.status === "resolved" &&
            item.record.answer.trim().length > 0
              ? ("resolved" as const)
              : ("pending" as const),
          updated_at: item.record.updatedAt || null,
        }));

      await downloadBriefPdf({
        original_request: result.original_request,
        brief,
        requirements: result.requirements,
        ambiguity_flags: result.ambiguity_flags,
        unresolved_decisions: result.unresolved_decisions,
        deliverables_checklist: checklist,
        completed_checklist_ids: completedChecklistIds,
        client_questions: questions,
        acceptance_criteria: result.acceptance_criteria ?? [],
        clarification_responses: clarificationResponses,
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
    const source = originalBriefSnapshot ?? result?.brief;
    if (!source) return;
    setBrief(cloneBriefDraft(source));
    showToast("Brief reset to original AI draft");
  }

  function handleSaveClarificationAnswer(
    decisionId: string,
    question: string,
    answer: string
  ): ClarificationMutationResult {
    const res = saveClarificationAnswer(
      clarificationRecords,
      decisionId,
      question,
      answer
    );
    if (res.ok) {
      setClarificationRecords(res.records);
      if (analysisKey) {
        saveClarificationsForAnalysis(analysisKey, res.records);
      }
      showToast("Client answer saved");
    }
    return res;
  }

  function handleResolveClarification(
    decisionId: string,
    question: string,
    answer: string
  ): ClarificationMutationResult {
    const res = resolveClarificationDecision(
      clarificationRecords,
      decisionId,
      question,
      answer
    );
    if (res.ok) {
      setClarificationRecords(res.records);
      if (analysisKey) {
        saveClarificationsForAnalysis(analysisKey, res.records);
      }
      showToast("Decision marked resolved");
    }
    return res;
  }

  function handleReopenClarification(decisionId: string, question: string) {
    const next = reopenClarificationDecision(
      clarificationRecords,
      decisionId,
      question
    );
    setClarificationRecords(next);
    if (analysisKey) {
      saveClarificationsForAnalysis(analysisKey, next);
    }
    showToast("Decision reopened");
  }

  function handleClearClarificationAnswer(
    decisionId: string,
    question: string
  ) {
    const next = clearClarificationAnswer(
      clarificationRecords,
      decisionId,
      question
    );
    setClarificationRecords(next);
    if (analysisKey) {
      saveClarificationsForAnalysis(analysisKey, next);
    }
    showToast("Client answer cleared");
  }

  function resetWorkspace() {
    setResult(null);
    setOriginalBriefSnapshot(null);
    setBrief(cloneBriefDraft(EMPTY_BRIEF));
    setError("");
    setHighlightedReqId(null);
    setActiveQuote(null);
    setClarificationRecords({});
    setStatusFilter("all");
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  function jumpToRequirement(reqId: string) {
    setTab("analysis");
    setStatusFilter("all");
    setHighlightedReqId(reqId);
    if (scrollTimerRef.current !== null) {
      window.clearTimeout(scrollTimerRef.current);
    }
    if (highlightTimerRef.current !== null) {
      window.clearTimeout(highlightTimerRef.current);
    }
    scrollTimerRef.current = window.setTimeout(() => {
      document
        .getElementById(`req-${reqId}`)
        ?.scrollIntoView({ behavior: "smooth", block: "center" });
      scrollTimerRef.current = null;
    }, 60);
    highlightTimerRef.current = window.setTimeout(() => {
      setHighlightedReqId(null);
      highlightTimerRef.current = null;
    }, 2400);
  }

  const getFullBrief = () =>
    result
      ? formatFullBriefMarkdown(
          brief,
          checklist,
          completedIds,
          questions,
          result,
          briefEdited,
          decisionItems
        )
      : "";

  const tabs: Array<[Tab, string, LucideIcon]> = [
    ["analysis", "Requirement review", ShieldCheck],
    ["clarifications", "Clarifications", HelpCircle],
    ["brief", "Draft brief", FileText],
    ["compare", "Compare changes", GitCompare],
    ["checklist", "Deliverables", ClipboardList],
    ["questions", "Client questions", MessageSquareText],
  ];

  const healthLabel =
    apiHealth === "online"
      ? "API online"
      : apiHealth === "waking"
      ? "Waking up…"
      : apiHealth === "offline"
      ? "API offline"
      : "Checking API…";

  const healthTitle =
    apiHealth === "waking"
      ? "The backend is waking up from sleep (Render Free cold start). You can still submit a request."
      : apiHealth === "offline"
      ? "Health check could not reach the backend yet. You can still try submitting a request."
      : healthLabel;

  return (
    <div className="app">
      <header className="topbar">
        <a className="brand" href="#" aria-label="BriefReady home">
          <BriefReadyLogo size={34} />
          brief<span>ready</span>
        </a>
        <div className="top-right">
          <span
            className={`health-badge ${apiHealth}`}
            title={healthTitle}
            role="status"
            aria-live="polite"
          >
            <i />
            {healthLabel}
          </span>
          <span className="workspace-label">Requirement clarity workspace</span>
          <button
            type="button"
            className="theme-toggle"
            onClick={() => setTheme((t) => (t === "dark" ? "light" : "dark"))}
            aria-label={
              theme === "dark" ? "Switch to light mode" : "Switch to dark mode"
            }
            title={theme === "dark" ? "Light mode" : "Dark mode"}
          >
            {theme === "dark" ? <Sun size={16} /> : <Moon size={16} />}
          </button>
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
              <div className="sample-pills" role="group" aria-label="Sample project requests">
                <span className="sample-label">Samples:</span>
                {SAMPLES.map((sample) => (
                  <button
                    type="button"
                    key={sample.label}
                    className="sample-pill"
                    disabled={loading}
                    onClick={() => {
                      setRequest(sample.text);
                      setError("");
                    }}
                  >
                    {sample.label}
                  </button>
                ))}
              </div>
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
                Extracting verbatim evidence spans, classifying requirements, and
                validating every quote…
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

        {loading && !result && (
          <section className="results" aria-label="Analysis in progress">
            <ReadinessPanel readiness={readiness} loading />
          </section>
        )}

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

            <ReadinessPanel
              key={analysisVersion}
              readiness={readiness}
              loading={loading}
              onJumpToRequirement={jumpToRequirement}
              onOpenClarifications={() => setTab("clarifications")}
            />

            <div className="summary">
              <div>
                <Quote size={16} />
                <section>
                  <div className="summary-head">
                    <b>Original request preserved (immutable)</b>
                    {activeQuote && (
                      <button
                        type="button"
                        className="clear-highlight"
                        onClick={() => setActiveQuote(null)}
                      >
                        <X size={11} /> Clear highlight
                      </button>
                    )}
                  </div>
                  <p>{renderHighlightedRequest(result.original_request, activeQuote)}</p>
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
                  {id === "clarifications" && (
                    <i>
                      {clarificationCounts.total > 0
                        ? `${clarificationCounts.resolved}/${clarificationCounts.total}`
                        : 0}
                    </i>
                  )}
                  {id === "compare" && (
                    <i>{briefComparison.summary.changedSections}</i>
                  )}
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
                          <button
                            type="button"
                            className={`quote-btn ${activeQuote === item.evidence_quote ? "active" : ""}`}
                            title="Click to highlight this exact quote in the original request"
                            onClick={() =>
                              setActiveQuote((prev) =>
                                prev === item.evidence_quote ? null : item.evidence_quote ?? null
                              )
                            }
                          >
                            <Quote size={13} /> “{item.evidence_quote}”
                          </button>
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
                          <button
                            type="button"
                            className={`side-quote quote-btn-sm ${activeQuote === flag.evidence_quote ? "active" : ""}`}
                            title="Highlight this quote in the original request"
                            onClick={() =>
                              setActiveQuote((prev) =>
                                prev === flag.evidence_quote ? null : flag.evidence_quote
                              )
                            }
                          >
                            <Quote size={11} /> “{flag.evidence_quote}”
                          </button>
                          <small>Ask: {flag.clarification_needed}</small>
                        </div>
                      ))
                    ) : (
                      <p className="sub">No specific vague terms were flagged.</p>
                    )}
                  </section>

                  <section className="side-card">
                    <div className="side-card-head-row">
                      <h3>
                        <HelpCircle size={16} /> Decisions still missing (
                        {clarificationCounts.pending})
                      </h3>
                      {decisionItems.length > 0 && (
                        <button
                          type="button"
                          className="trace-link"
                          onClick={() => setTab("clarifications")}
                        >
                          Resolve
                        </button>
                      )}
                    </div>
                    {decisionItems.length ? (
                      decisionItems.map((dec) => {
                        const isResolved = dec.record.status === "resolved";
                        return (
                          <div className="side-item" key={dec.decisionId}>
                            <div className="side-item-head">
                              <b>{dec.decision}</b>
                              <span
                                className={
                                  isResolved
                                    ? "clarification-status resolved"
                                    : `priority ${dec.priority}`
                                }
                              >
                                {isResolved ? "Resolved" : dec.priority}
                              </span>
                            </div>
                            <p>{dec.whyItMatters}</p>
                            {isResolved ? (
                              <small className="side-resolved-note">
                                Client answer: {dec.record.answer}
                              </small>
                            ) : (
                              <small>Ask: {dec.suggestedQuestion}</small>
                            )}
                          </div>
                        );
                      })
                    ) : (
                      <p className="sub">
                        No additional unresolved decisions were identified.
                      </p>
                    )}
                  </section>
                </div>
              </div>
            )}

            {tab === "clarifications" && (
              <ClarificationWorkspace
                key={analysisVersion}
                items={decisionItems}
                onSaveAnswer={handleSaveClarificationAnswer}
                onResolve={handleResolveClarification}
                onReopen={handleReopenClarification}
                onClearAnswer={handleClearClarificationAnswer}
              />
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
                      className="secondary"
                      onClick={handleDownloadMarkdown}
                    >
                      <FileDown size={14} /> Download .md
                    </button>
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
                      {copied === "brief" ? "Copied" : "Copy complete brief"}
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
                    <div className="list-label-row">
                      <label>Confirmed scope (AI-verified confirmed items)</label>
                      <button
                        type="button"
                        className="add-item-btn"
                        onClick={() => addBriefListItem("confirmed_scope")}
                      >
                        <Plus size={12} /> Add
                      </button>
                    </div>
                    {brief.confirmed_scope.length ? (
                      brief.confirmed_scope.map((item, i) => (
                        <div className="list-edit-row" key={`confirmed-${i}`}>
                          <textarea
                            className="list-edit"
                            rows={2}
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
                          <button
                            type="button"
                            className="remove-item-btn"
                            aria-label="Remove confirmed scope item"
                            title="Remove item"
                            onClick={() =>
                              removeBriefListItem("confirmed_scope", i)
                            }
                          >
                            <Trash2 size={13} />
                          </button>
                        </div>
                      ))
                    ) : (
                      <div className="empty-state">
                        No confirmed scope items were extracted.
                      </div>
                    )}
                  </div>
                  <div>
                    <div className="list-label-row">
                      <label>To be confirmed</label>
                      <button
                        type="button"
                        className="add-item-btn"
                        onClick={() => addBriefListItem("unresolved_fields")}
                      >
                        <Plus size={12} /> Add
                      </button>
                    </div>
                    {brief.unresolved_fields.length ? (
                      brief.unresolved_fields.map((item, i) => (
                        <div className="list-edit-row" key={`tbc-${i}`}>
                          <textarea
                            className="list-edit tbc"
                            rows={2}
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
                          <button
                            type="button"
                            className="remove-item-btn"
                            aria-label="Remove unresolved item"
                            title="Remove item"
                            onClick={() =>
                              removeBriefListItem("unresolved_fields", i)
                            }
                          >
                            <Trash2 size={13} />
                          </button>
                        </div>
                      ))
                    ) : (
                      <div className="empty-state">
                        No unresolved fields remaining.
                      </div>
                    )}
                  </div>
                </div>

                <div className="assumptions-block">
                  <div className="list-label-row">
                    <label>Assumptions</label>
                    <button
                      type="button"
                      className="add-item-btn"
                      onClick={() => addBriefListItem("assumptions")}
                    >
                      <Plus size={12} /> Add
                    </button>
                  </div>
                  {brief.assumptions.length ? (
                    brief.assumptions.map((item, i) => (
                      <div className="list-edit-row" key={`assumption-${i}`}>
                        <textarea
                          className="list-edit"
                          rows={2}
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
                        <button
                          type="button"
                          className="remove-item-btn"
                          aria-label="Remove assumption"
                          title="Remove item"
                          onClick={() => removeBriefListItem("assumptions", i)}
                        >
                          <Trash2 size={13} />
                        </button>
                      </div>
                    ))
                  ) : (
                    <div className="empty-state">
                      No assumptions recorded (BriefReady avoids inventing
                      client commitments).
                    </div>
                  )}
                </div>

                {(result.acceptance_criteria?.length ?? 0) > 0 && (() => {
                  const explicitCriteria = (
                    result.acceptance_criteria ?? []
                  ).filter((ac) => ac.basis === "explicit");
                  const suggestedCriteria = (
                    result.acceptance_criteria ?? []
                  ).filter((ac) => ac.basis === "suggested");

                  return (
                    <section
                      className="ac-block"
                      aria-label="Acceptance criteria"
                    >
                      <div className="ac-header">
                        <h4>Acceptance criteria</h4>
                        <p>
                          Explicit evidence-supported criteria are kept strictly
                          separate from suggested proposals requiring client
                          confirmation. Suggestions do not affect project
                          readiness or confirmed scope.
                        </p>
                      </div>

                      {explicitCriteria.length > 0 && (
                        <div className="ac-group">
                          <h5>Evidence-supported criteria</h5>
                          {explicitCriteria.map((ac) => (
                            <article className="ac-card explicit" key={ac.id}>
                              <div className="ac-meta">
                                <span className="req-id">{ac.id}</span>
                                <span className="ac-badge explicit">
                                  Explicitly supported
                                </span>
                                {ac.source_requirement_id && (
                                  <button
                                    type="button"
                                    className="trace-link"
                                    onClick={() =>
                                      jumpToRequirement(
                                        ac.source_requirement_id!
                                      )
                                    }
                                  >
                                    Source: {ac.source_requirement_id}
                                  </button>
                                )}
                              </div>
                              <p className="ac-text">{ac.criterion}</p>
                              {ac.evidence_quote && (
                                <blockquote className="ac-quote">
                                  <Quote size={12} aria-hidden="true" /> “
                                  {ac.evidence_quote}”
                                </blockquote>
                              )}
                            </article>
                          ))}
                        </div>
                      )}

                      {suggestedCriteria.length > 0 && (
                        <div className="ac-group">
                          <h5>Suggested criteria</h5>
                          {suggestedCriteria.map((ac) => (
                            <article className="ac-card suggested" key={ac.id}>
                              <div className="ac-meta">
                                <span className="req-id">{ac.id}</span>
                                <span className="ac-badge suggested">
                                  Suggested — requires client confirmation
                                </span>
                              </div>
                              <p className="ac-text">{ac.criterion}</p>
                            </article>
                          ))}
                        </div>
                      )}
                    </section>
                  );
                })()}
              </section>
            )}

            {tab === "compare" && (
              <BriefComparisonWorkspace
                key={analysisVersion}
                comparison={briefComparison}
                onResetToOriginal={resetBriefToAiDraft}
              />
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
                    <p className="status-legend" role="note">
                      Requirement status indicates how clearly the client
                      specified the scope. Checklist progress indicates whether
                      the deliverable has been completed. Project readiness
                      indicates whether enough information is available to
                      proceed confidently.
                    </p>
                  </div>
                  <div className="head-actions">
                    {checklist.length > 0 && (
                      <>
                        <button
                          type="button"
                          className="secondary"
                          onClick={() => toggleAllChecklist(true)}
                        >
                          Mark all done
                        </button>
                        <button
                          type="button"
                          className="secondary"
                          onClick={() => toggleAllChecklist(false)}
                        >
                          Clear all
                        </button>
                      </>
                    )}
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
                </div>

                {checklist.length ? (
                  checklist.map((item, idx) => {
                    const isDone = Boolean(completedIds[item.id]);
                    const specLabel = formatChecklistSpecStatus(item.status);
                    const progressLabel = formatChecklistCompletion(
                      completedIds,
                      item.id
                    );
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
                              {specLabel}
                            </span>
                            <span
                              className={`check-progress ${
                                isDone ? "completed" : "not_started"
                              }`}
                            >
                              {progressLabel}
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
                  onClick={handleDownloadMarkdown}
                >
                  <FileDown size={14} /> Download .md
                </button>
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

      {toast && (
        <div className="toast" role="status" aria-live="polite">
          <Check size={14} /> {toast}
        </div>
      )}
    </div>
  );
}
