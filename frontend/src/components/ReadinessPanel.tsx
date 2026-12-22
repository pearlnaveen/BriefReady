import { useState } from "react";
import {
  AlertTriangle,
  ArrowUpRight,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  CircleAlert,
  ClipboardCheck,
  LoaderCircle,
} from "lucide-react";
import type { ProjectReadiness, ReadinessStatus } from "../readiness";

const DEFAULT_VISIBLE_RECOMMENDATIONS = 6;

interface ReadinessPanelProps {
  readiness: ProjectReadiness;
  loading?: boolean;
  onJumpToRequirement?: (reqId: string) => void;
  onOpenClarifications?: () => void;
}

const STATUS_META: Record<
  ReadinessStatus,
  { className: string; title: string }
> = {
  READY: {
    className: "ready",
    title: "Ready for development",
  },
  NEEDS_CLARIFICATION: {
    className: "clarification",
    title: "Needs client clarification",
  },
  INCOMPLETE: {
    className: "incomplete",
    title: "Brief is incomplete",
  },
};

function StatusIcon({ status }: { status: ReadinessStatus }) {
  if (status === "READY") {
    return <CheckCircle2 size={20} aria-hidden="true" />;
  }
  if (status === "NEEDS_CLARIFICATION") {
    return <AlertTriangle size={20} aria-hidden="true" />;
  }
  return <CircleAlert size={20} aria-hidden="true" />;
}

export function ReadinessPanel({
  readiness,
  loading = false,
  onJumpToRequirement,
  onOpenClarifications,
}: ReadinessPanelProps) {
  const [expanded, setExpanded] = useState(false);

  if (loading) {
    return (
      <section
        className="readiness-panel loading"
        role="region"
        aria-label="Project readiness status"
        aria-busy="true"
      >
        <div className="readiness-loading">
          <LoaderCircle className="spin" size={18} aria-hidden="true" />
          <div>
            <small>PROJECT READINESS</small>
            <strong>Evaluating brief completeness…</strong>
            <p>
              Checking confirmed requirements, missing items, vague wording, and
              unresolved decisions.
            </p>
          </div>
        </div>
      </section>
    );
  }

  if (!readiness.hasAnalysis) {
    return (
      <section
        className="readiness-panel empty"
        role="region"
        aria-label="Project readiness status"
      >
        <div className="readiness-empty">
          <ClipboardCheck size={18} aria-hidden="true" />
          <div>
            <small>PROJECT READINESS</small>
            <p>
              Submit a project request to see whether your brief is ready for
              development, needs clarification, or is incomplete.
            </p>
          </div>
        </div>
      </section>
    );
  }

  const meta = STATUS_META[readiness.status];
  const { counts, recommendations } = readiness;
  const hasOverflow = recommendations.length > DEFAULT_VISIBLE_RECOMMENDATIONS;
  const visibleRecommendations =
    expanded || !hasOverflow
      ? recommendations
      : recommendations.slice(0, DEFAULT_VISIBLE_RECOMMENDATIONS);

  const metrics: Array<{ label: string; value: number; tone: string }> = [
    { label: "Confirmed (AI)", value: counts.confirmed, tone: "confirmed" },
    { label: "Unclear", value: counts.unclear, tone: "unclear" },
    { label: "Missing", value: counts.missing, tone: "missing" },
    {
      label:
        counts.totalDecisions > 0
          ? `Pending decisions (${counts.resolvedDecisions}/${counts.totalDecisions} resolved)`
          : "Unresolved decisions",
      value: counts.unresolvedDecisions,
      tone: counts.unresolvedDecisions > 0 ? "unclear" : "neutral",
    },
    {
      label: "Client questions",
      value: counts.openQuestions,
      tone: counts.openQuestions > 0 ? "accent" : "neutral",
    },
  ];

  return (
    <section
      className={`readiness-panel ${meta.className}`}
      role="region"
      aria-label="Project readiness assessment"
    >
      <div className="readiness-top">
        <div className="readiness-status-block" role="status" aria-live="polite">
          <span className={`readiness-icon ${meta.className}`}>
            <StatusIcon status={readiness.status} />
          </span>
          <div>
            <div className="readiness-kicker-row">
              <small>PROJECT READINESS</small>
              <span className={`readiness-badge ${meta.className}`}>
                {readiness.label}
              </span>
            </div>
            <h3>{meta.title}</h3>
            <p>{readiness.summary}</p>
            {counts.resolvedDecisions > 0 && (
              <p className="readiness-client-note">
                {counts.resolvedDecisions} of {counts.totalDecisions} decision
                {counts.totalDecisions === 1 ? "" : "s"} resolved by client
                input. Original AI requirements and evidence quotes remain
                unchanged.
              </p>
            )}
          </div>
        </div>
        {onOpenClarifications && counts.totalDecisions > 0 && (
          <button
            type="button"
            className="secondary readiness-cta"
            onClick={onOpenClarifications}
          >
            {counts.unresolvedDecisions > 0
              ? `Resolve decisions (${counts.unresolvedDecisions})`
              : "View resolutions"}
          </button>
        )}
      </div>

      <div className="readiness-metrics" aria-label="Readiness metrics">
        {metrics.map((metric) => (
          <div className={`readiness-metric ${metric.tone}`} key={metric.label}>
            <b>{metric.value}</b>
            <span>{metric.label}</span>
          </div>
        ))}
      </div>

      {recommendations.length > 0 ? (
        <div className="readiness-recs">
          <div className="readiness-recs-head">
            <span>Actionable items blocking readiness</span>
            <small>{recommendations.length}</small>
          </div>
          <ul className="readiness-list">
            {visibleRecommendations.map((rec) => (
              <li className="readiness-item" key={rec.id}>
                <div className="readiness-item-badges">
                  <span className={`priority ${rec.priority}`}>
                    {rec.priority}
                  </span>
                  <span className="readiness-source">{rec.sourceLabel}</span>
                </div>
                <span className="readiness-item-text">{rec.text}</span>
                {rec.sourceRequirementId && onJumpToRequirement && (
                  <button
                    type="button"
                    className="readiness-trace"
                    onClick={() => onJumpToRequirement(rec.sourceRequirementId!)}
                  >
                    {rec.sourceRequirementId}
                    <ArrowUpRight size={12} aria-hidden="true" />
                  </button>
                )}
              </li>
            ))}
          </ul>
          {hasOverflow && (
            <button
              type="button"
              className="readiness-toggle"
              aria-expanded={expanded}
              onClick={() => setExpanded((prev) => !prev)}
            >
              {expanded ? (
                <>
                  Show fewer <ChevronUp size={13} aria-hidden="true" />
                </>
              ) : (
                <>
                  Show all {recommendations.length} items{" "}
                  <ChevronDown size={13} aria-hidden="true" />
                </>
              )}
            </button>
          )}
        </div>
      ) : (
        <div className="readiness-clear">
          <CheckCircle2 size={15} aria-hidden="true" />
          <span>
            No blockers detected. Review the confirmed scope and export or share
            your brief when ready.
          </span>
        </div>
      )}
    </section>
  );
}
