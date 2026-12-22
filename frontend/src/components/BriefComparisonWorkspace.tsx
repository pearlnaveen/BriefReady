import { useState } from "react";
import {
  CheckCircle2,
  Columns2,
  Rows3,
  Undo2,
} from "lucide-react";
import type { BriefComparison, DiffKind } from "../briefDiff";

type DiffViewMode = "side-by-side" | "unified";

interface BriefComparisonWorkspaceProps {
  comparison: BriefComparison;
  onResetToOriginal: () => void;
}

const SECTION_BADGE_LABEL: Record<DiffKind, string> = {
  unchanged: "Unchanged",
  added: "Added",
  removed: "Removed",
  modified: "Modified",
};

export function BriefComparisonWorkspace({
  comparison,
  onResetToOriginal,
}: BriefComparisonWorkspaceProps) {
  const [viewMode, setViewMode] = useState<DiffViewMode>("side-by-side");
  const [changedOnly, setChangedOnly] = useState(false);
  const [confirmingReset, setConfirmingReset] = useState(false);

  const { summary, hasChanges, sections } = comparison;
  const visibleSections = changedOnly
    ? sections.filter((section) => section.status !== "unchanged")
    : sections;

  const handleConfirmReset = () => {
    onResetToOriginal();
    setConfirmingReset(false);
  };

  return (
    <section
      className="editor compare-workspace"
      aria-label="Before and after brief comparison"
    >
      <div className="editor-head">
        <div>
          <div className="title-with-badge">
            <h3>Before &amp; after comparison</h3>
            <span className={`origin-badge ${hasChanges ? "edited" : "ai"}`}>
              {hasChanges
                ? `${summary.totalChanges} change${summary.totalChanges === 1 ? "" : "s"}`
                : "Matches AI draft"}
            </span>
          </div>
          <p>
            Compares the immutable AI-generated snapshot against your current
            draft. Manual edits never alter original evidence, requirements,
            readiness status, or saved clarification answers.
          </p>
        </div>

        <div className="head-actions">
          {hasChanges &&
            (confirmingReset ? (
              <div
                className="clear-confirm-group"
                role="group"
                aria-label="Confirm resetting brief to original AI snapshot"
              >
                <button
                  type="button"
                  className="danger-btn"
                  onClick={handleConfirmReset}
                >
                  Confirm reset
                </button>
                <button
                  type="button"
                  className="secondary"
                  onClick={() => setConfirmingReset(false)}
                >
                  Cancel
                </button>
              </div>
            ) : (
              <button
                type="button"
                className="secondary"
                onClick={() => setConfirmingReset(true)}
              >
                <Undo2 size={14} aria-hidden="true" /> Reset to original
              </button>
            ))}
        </div>
      </div>

      <div className="compare-summary" aria-label="Change summary">
        <div className="compare-stat modified">
          <b>{summary.modifiedLines}</b>
          <span>Modified</span>
        </div>
        <div className="compare-stat added">
          <b>+{summary.addedLines}</b>
          <span>Added</span>
        </div>
        <div className="compare-stat removed">
          <b>-{summary.removedLines}</b>
          <span>Removed</span>
        </div>
        <div className="compare-stat sections">
          <b>
            {summary.changedSections}/{summary.totalSections}
          </b>
          <span>Changed sections</span>
        </div>
      </div>

      {!hasChanges ? (
        <div className="compare-empty" role="status">
          <CheckCircle2 size={20} aria-hidden="true" />
          <div>
            <strong>Original and current briefs match</strong>
            <p>
              No edits have been made since the AI-generated snapshot was
              captured. Update any field in the Draft brief tab to inspect
              changes here.
            </p>
          </div>
        </div>
      ) : (
        <>
          <div className="compare-toolbar">
            <div
              className="view-toggle"
              role="group"
              aria-label="Diff view mode"
            >
              <button
                type="button"
                className={viewMode === "side-by-side" ? "active" : ""}
                aria-pressed={viewMode === "side-by-side"}
                onClick={() => setViewMode("side-by-side")}
              >
                <Columns2 size={14} aria-hidden="true" /> Side-by-side
              </button>
              <button
                type="button"
                className={viewMode === "unified" ? "active" : ""}
                aria-pressed={viewMode === "unified"}
                onClick={() => setViewMode("unified")}
              >
                <Rows3 size={14} aria-hidden="true" /> Unified diff
              </button>
            </div>

            <button
              type="button"
              className={`filter-pill ${changedOnly ? "active" : ""}`}
              aria-pressed={changedOnly}
              onClick={() => setChangedOnly((prev) => !prev)}
            >
              Changed sections only ({summary.changedSections})
            </button>
          </div>

          <div className="compare-sections">
            {visibleSections.map((section) => {
              const isEmptyBoth =
                section.unifiedLines.length === 0 &&
                section.sideBySideRows.length === 0;

              return (
                <article
                  className={`diff-section ${section.status}`}
                  key={section.key}
                >
                  <header className="diff-section-head">
                    <div className="diff-section-title">
                      <h4>{section.label}</h4>
                      <span className={`diff-badge ${section.status}`}>
                        {SECTION_BADGE_LABEL[section.status]}
                      </span>
                    </div>
                    <div className="diff-section-counts">
                      {section.modifiedCount > 0 && (
                        <span className="cnt-mod">
                          ~{section.modifiedCount}
                        </span>
                      )}
                      {section.addedCount > 0 && (
                        <span className="cnt-add">+{section.addedCount}</span>
                      )}
                      {section.removedCount > 0 && (
                        <span className="cnt-rem">-{section.removedCount}</span>
                      )}
                    </div>
                  </header>

                  {isEmptyBoth ? (
                    <div className="diff-empty-section">Empty in both versions.</div>
                  ) : viewMode === "side-by-side" ? (
                    <div className="diff-sbs">
                      <div className="diff-sbs-labels">
                        <span>Original AI snapshot</span>
                        <span>Current edited draft</span>
                      </div>
                      {section.sideBySideRows.map((row, idx) => (
                        <div className={`diff-sbs-row ${row.kind}`} key={idx}>
                          <div
                            className={`diff-cell left ${
                              row.kind === "removed" || row.kind === "modified"
                                ? "highlight-removed"
                                : ""
                            }`}
                          >
                            <span className="diff-ln">
                              {row.origLine ?? ""}
                            </span>
                            <span className="diff-text">
                              {row.leftText !== null ? (
                                row.leftText || "\u00a0"
                              ) : (
                                <em className="diff-placeholder">—</em>
                              )}
                            </span>
                          </div>
                          <div
                            className={`diff-cell right ${
                              row.kind === "added" || row.kind === "modified"
                                ? "highlight-added"
                                : ""
                            }`}
                          >
                            <span className="diff-ln">
                              {row.editLine ?? ""}
                            </span>
                            <span className="diff-text">
                              {row.rightText !== null ? (
                                row.rightText || "\u00a0"
                              ) : (
                                <em className="diff-placeholder">—</em>
                              )}
                            </span>
                          </div>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <div className="diff-unified">
                      {section.unifiedLines.map((line, idx) => (
                        <div className={`diff-uni-row ${line.kind}`} key={idx}>
                          <span className="diff-ln">{line.origLine ?? ""}</span>
                          <span className="diff-ln">{line.editLine ?? ""}</span>
                          <span className="diff-sigil" aria-hidden="true">
                            {line.kind === "added"
                              ? "+"
                              : line.kind === "removed"
                              ? "-"
                              : " "}
                          </span>
                          <span className="diff-text">
                            {line.text || "\u00a0"}
                          </span>
                        </div>
                      ))}
                    </div>
                  )}
                </article>
              );
            })}
          </div>
        </>
      )}
    </section>
  );
}
