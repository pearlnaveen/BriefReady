import { useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  Check,
  CheckCircle2,
  ClipboardCheck,
  RotateCcw,
  Save,
  Trash2,
} from "lucide-react";
import type {
  ClarificationDecisionItem,
  ClarificationMutationResult,
} from "../clarifications";
import { getClarificationCounts } from "../clarifications";

type FilterMode = "all" | "pending" | "resolved";

interface ClarificationWorkspaceProps {
  items: ClarificationDecisionItem[];
  onSaveAnswer: (
    decisionId: string,
    question: string,
    answer: string
  ) => ClarificationMutationResult;
  onResolve: (
    decisionId: string,
    question: string,
    answer: string
  ) => ClarificationMutationResult;
  onReopen: (decisionId: string, question: string) => void;
  onClearAnswer: (decisionId: string, question: string) => void;
}

function formatTimestamp(iso: string): string {
  if (!iso) return "";
  try {
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return "";
    return date.toLocaleString(undefined, {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return "";
  }
}

export function ClarificationWorkspace({
  items,
  onSaveAnswer,
  onResolve,
  onReopen,
  onClearAnswer,
}: ClarificationWorkspaceProps) {
  const [filter, setFilter] = useState<FilterMode>("all");
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [confirmClearId, setConfirmClearId] = useState<string | null>(null);
  const [savedNoticeId, setSavedNoticeId] = useState<string | null>(null);
  const savedNoticeTimerRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (savedNoticeTimerRef.current !== null) {
        window.clearTimeout(savedNoticeTimerRef.current);
      }
    };
  }, []);

  const counts = getClarificationCounts(items);
  const progressPct =
    counts.total > 0 ? Math.round((counts.resolved / counts.total) * 100) : 0;

  const filteredItems = items.filter((item) => {
    if (filter === "all") return true;
    return item.record.status === filter;
  });

  const getDraftValue = (item: ClarificationDecisionItem) =>
    Object.prototype.hasOwnProperty.call(drafts, item.decisionId)
      ? drafts[item.decisionId]
      : item.record.answer;

  const flashSaved = (decisionId: string) => {
    setSavedNoticeId(decisionId);
    if (savedNoticeTimerRef.current !== null) {
      window.clearTimeout(savedNoticeTimerRef.current);
    }
    savedNoticeTimerRef.current = window.setTimeout(() => {
      setSavedNoticeId((prev) => (prev === decisionId ? null : prev));
      savedNoticeTimerRef.current = null;
    }, 1800);
  };

  const handleSave = (item: ClarificationDecisionItem) => {
    const value = getDraftValue(item);
    const res = onSaveAnswer(item.decisionId, item.suggestedQuestion, value);
    if (!res.ok) {
      setErrors((prev) => ({
        ...prev,
        [item.decisionId]: res.error || "Enter a client answer before saving.",
      }));
      return;
    }
    setErrors((prev) => {
      const next = { ...prev };
      delete next[item.decisionId];
      return next;
    });
    setDrafts((prev) => {
      const next = { ...prev };
      delete next[item.decisionId];
      return next;
    });
    flashSaved(item.decisionId);
  };

  const handleResolve = (item: ClarificationDecisionItem) => {
    const value = getDraftValue(item);
    const res = onResolve(item.decisionId, item.suggestedQuestion, value);
    if (!res.ok) {
      setErrors((prev) => ({
        ...prev,
        [item.decisionId]:
          res.error || "A client answer is required to resolve this decision.",
      }));
      return;
    }
    setErrors((prev) => {
      const next = { ...prev };
      delete next[item.decisionId];
      return next;
    });
    setDrafts((prev) => {
      const next = { ...prev };
      delete next[item.decisionId];
      return next;
    });
    setConfirmClearId((prev) => (prev === item.decisionId ? null : prev));
    flashSaved(item.decisionId);
  };

  const handleClearConfirmed = (item: ClarificationDecisionItem) => {
    onClearAnswer(item.decisionId, item.suggestedQuestion);
    setDrafts((prev) => {
      const next = { ...prev };
      delete next[item.decisionId];
      return next;
    });
    setErrors((prev) => {
      const next = { ...prev };
      delete next[item.decisionId];
      return next;
    });
    setConfirmClearId(null);
  };

  if (items.length === 0) {
    return (
      <section className="editor clarification-workspace">
        <div className="editor-head">
          <div>
            <h3>Clarification resolution</h3>
            <p>
              Record client decisions independently without altering original AI
              analysis or evidence quotes.
            </p>
          </div>
        </div>
        <div className="clarification-empty">
          <ClipboardCheck size={20} aria-hidden="true" />
          <div>
            <strong>No unresolved decisions identified</strong>
            <p>
              This analysis did not report any material missing decisions to
              resolve. Review the Requirement review and Client questions tabs
              for any vague wording or remaining checks.
            </p>
          </div>
        </div>
      </section>
    );
  }

  return (
    <section
      className="editor clarification-workspace"
      aria-label="Interactive clarification resolution workspace"
    >
      <div className="editor-head">
        <div>
          <div className="title-with-badge">
            <h3>Clarification resolution</h3>
            <span className="origin-badge edited">Client-recorded inputs</span>
          </div>
          <p>
            Answers are stored locally for this project request and update
            project readiness immediately without changing original AI
            requirements or evidence quotes.
          </p>
        </div>
        <div className="clarification-progress" aria-live="polite">
          <strong>
            {counts.resolved} / {counts.total} resolved
          </strong>
          <div
            className="clarification-bar"
            role="progressbar"
            aria-valuenow={counts.resolved}
            aria-valuemin={0}
            aria-valuemax={counts.total}
            aria-label="Resolved clarification decisions"
          >
            <span style={{ width: `${progressPct}%` }} />
          </div>
        </div>
      </div>

      <div className="clarification-toolbar">
        <div
          className="filter-pills"
          role="group"
          aria-label="Filter decisions by resolution status"
        >
          <button
            type="button"
            className={`filter-pill ${filter === "all" ? "active" : ""}`}
            onClick={() => setFilter("all")}
          >
            All ({counts.total})
          </button>
          <button
            type="button"
            className={`filter-pill ${filter === "pending" ? "active" : ""}`}
            onClick={() => setFilter("pending")}
          >
            Pending ({counts.pending})
          </button>
          <button
            type="button"
            className={`filter-pill ${filter === "resolved" ? "active" : ""}`}
            onClick={() => setFilter("resolved")}
          >
            Resolved ({counts.resolved})
          </button>
        </div>
      </div>

      {filteredItems.length === 0 ? (
        <div className="empty-state">
          No {filter} decisions right now.
        </div>
      ) : (
        <div className="clarification-list">
          {filteredItems.map((item) => {
            const draft = getDraftValue(item);
            const hasUnsavedChanges =
              draft.trim() !== item.record.answer.trim();
            const isResolved = item.record.status === "resolved";
            const errorMsg = errors[item.decisionId];
            const updatedLabel = formatTimestamp(item.record.updatedAt);
            const hasSavedAnswer = item.record.answer.trim().length > 0;
            const inputId = `clarification-input-${item.decisionId}`;

            return (
              <article
                className={`clarification-card ${isResolved ? "resolved" : "pending"}`}
                key={item.decisionId}
              >
                <div className="clarification-card-top">
                  <div className="clarification-meta">
                    <span className="req-id">{item.decisionId}</span>
                    <span className={`priority ${item.priority}`}>
                      {item.priority}
                    </span>
                    <span
                      className={`clarification-status ${
                        isResolved ? "resolved" : "pending"
                      }`}
                    >
                      {isResolved ? "Resolved by client" : "Pending"}
                    </span>
                    {hasUnsavedChanges && (
                      <span className="unsaved-badge">Unsaved changes</span>
                    )}
                    {savedNoticeId === item.decisionId && !hasUnsavedChanges && (
                      <span className="saved-badge">
                        <Check size={11} aria-hidden="true" /> Saved
                      </span>
                    )}
                  </div>
                  {updatedLabel && (
                    <span className="clarification-time">
                      Updated {updatedLabel}
                    </span>
                  )}
                </div>

                <h4>{item.decision}</h4>
                <p className="clarification-impact">
                  <strong>Impact:</strong> {item.whyItMatters}
                </p>

                <div className="clarification-ai-question">
                  <small>AI-suggested question</small>
                  <span>{item.suggestedQuestion}</span>
                </div>

                <label htmlFor={inputId} className="clarification-answer-label">
                  Client answer (recorded separately from original evidence)
                </label>
                <textarea
                  id={inputId}
                  rows={2}
                  value={draft}
                  placeholder="Enter the client's decision or clarification response..."
                  aria-invalid={Boolean(errorMsg)}
                  aria-describedby={
                    errorMsg ? `${inputId}-error` : undefined
                  }
                  onChange={(e) => {
                    const value = e.target.value;
                    setDrafts((prev) => ({
                      ...prev,
                      [item.decisionId]: value,
                    }));
                    if (errorMsg) {
                      setErrors((prev) => {
                        const next = { ...prev };
                        delete next[item.decisionId];
                        return next;
                      });
                    }
                  }}
                  onKeyDown={(e) => {
                    if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
                      e.preventDefault();
                      handleSave(item);
                    }
                  }}
                />

                {errorMsg && (
                  <div
                    id={`${inputId}-error`}
                    className="clarification-error"
                    role="alert"
                  >
                    <AlertCircle size={13} aria-hidden="true" />
                    <span>{errorMsg}</span>
                  </div>
                )}

                <div className="clarification-actions">
                  <button
                    type="button"
                    className="secondary"
                    onClick={() => handleSave(item)}
                  >
                    <Save size={13} aria-hidden="true" />
                    Save answer
                  </button>

                  {isResolved ? (
                    <button
                      type="button"
                      className="secondary"
                      onClick={() => {
                        onReopen(item.decisionId, item.suggestedQuestion);
                        setConfirmClearId((prev) =>
                          prev === item.decisionId ? null : prev
                        );
                      }}
                    >
                      <RotateCcw size={13} aria-hidden="true" />
                      Reopen
                    </button>
                  ) : (
                    <button
                      type="button"
                      className="primary small"
                      onClick={() => handleResolve(item)}
                    >
                      <CheckCircle2 size={13} aria-hidden="true" />
                      Mark resolved
                    </button>
                  )}

                  {(hasSavedAnswer || draft.length > 0) &&
                    (confirmClearId === item.decisionId ? (
                      <div
                        className="clear-confirm-group"
                        role="group"
                        aria-label="Confirm clearing client answer"
                      >
                        <button
                          type="button"
                          className="danger-btn"
                          onClick={() => handleClearConfirmed(item)}
                        >
                          Confirm clear
                        </button>
                        <button
                          type="button"
                          className="secondary"
                          onClick={() => setConfirmClearId(null)}
                        >
                          Cancel
                        </button>
                      </div>
                    ) : (
                      <button
                        type="button"
                        className="secondary danger-outline"
                        onClick={() => setConfirmClearId(item.decisionId)}
                      >
                        <Trash2 size={13} aria-hidden="true" />
                        Clear answer
                      </button>
                    ))}
                </div>
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
}
