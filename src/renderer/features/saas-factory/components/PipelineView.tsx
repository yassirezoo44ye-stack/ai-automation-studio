import { useState, useCallback } from "react";
import { useTranslation } from "react-i18next";
import { PhaseCard } from "./PhaseCard";
import type { FactoryPhase, FactoryProject, SecurityFinding, SecurityReviewCheckpoint } from "../types/saasFactory.types";

const DELETE_ALLOWED: FactoryPhase[] = ["FAILED", "CANCELLED", "PENDING_REVIEW", "LIVE"];

const PHASE_ORDER: FactoryPhase[] = [
  "IDEA", "BLUEPRINT", "BUILDING", "TESTING",
  "VERIFYING", "DEPLOYING", "LIVE",
];

type DisplayStatus = "pending" | "active" | "done" | "failed" | "reviewed";

function record(value: unknown): Record<string, unknown> | undefined {
  return value && typeof value === "object" && !Array.isArray(value)
    ? value as Record<string, unknown> : undefined;
}

function savedInWorkspace(project: FactoryProject): boolean {
  return project.phase === "LIVE" && !!project.completed_at &&
    !!project.flow_creation_id &&
    record(project.checkpoint.DEPLOYING)?.creation_id === project.flow_creation_id &&
    record(project.checkpoint.LIVE)?.creation_id === project.flow_creation_id;
}

function phaseStatus(phase: FactoryPhase, project: FactoryProject): DisplayStatus {
  const checkpoint = project.checkpoint;
  const complete = (p: FactoryPhase) => {
    const output = record(checkpoint[p]);
    if (!output) return false;
    if (p === "BUILDING") return ["completed", "ready"].includes(String(output.build_status));
    if (p === "LIVE") return savedInWorkspace(project);
    return true;
  };
  const index = PHASE_ORDER.indexOf(phase);
  const reviewed = phase === "TESTING" || phase === "VERIFYING";
  const done: DisplayStatus = reviewed ? "reviewed" : "done";
  if (project.phase === "FAILED") {
    const firstIncomplete = PHASE_ORDER.findIndex(p => !complete(p));
    const failedIndex = firstIncomplete === -1 ? PHASE_ORDER.length - 1 : firstIncomplete;
    return index < failedIndex ? done : index === failedIndex ? "failed" : "pending";
  }
  const currentIndex = project.phase === "PENDING_REVIEW"
    ? PHASE_ORDER.indexOf("DEPLOYING") : PHASE_ORDER.indexOf(project.phase);
  if (index < currentIndex) return complete(phase) ? done : "pending";
  if (index === currentIndex && project.phase !== "PENDING_REVIEW") {
    return phase === "LIVE" && complete(phase) ? done : "active";
  }
  return "pending";
}

const SEVERITY_COLOR: Record<string, string> = {
  info:     "#6b7280",
  warn:     "#d97706",
  critical: "#ef4444",
};
const SEVERITY_ICON: Record<string, string> = {
  info:     "ℹ",
  warn:     "⚠",
  critical: "✕",
};

interface SecurityReviewPanelProps {
  project: FactoryProject;
  onApprove: () => Promise<void>;
  onReject: (reason: string) => Promise<void>;
}

function SecurityReviewPanel({ project, onApprove, onReject }: SecurityReviewPanelProps) {
  const { t } = useTranslation("saas-factory");
  const [rejectMode, setRejectMode] = useState(false);
  const [rejectReason, setRejectReason] = useState("");
  const [actionLoading, setActionLoading] = useState(false);

  const verifying = (record(project.checkpoint.VERIFYING) ?? {}) as Partial<SecurityReviewCheckpoint>;
  const validFindings = Array.isArray(verifying.findings) && verifying.findings.every(f =>
    f && ["info", "warn", "critical"].includes(f.severity) &&
    typeof f.area === "string" && typeof f.note === "string"
  );
  const reportValid = validFindings && verifying.overall === "warn" &&
    typeof verifying.rls_covered === "boolean" &&
    !verifying.findings?.some(f => f.severity === "critical");
  const findings: SecurityFinding[] = validFindings ? verifying.findings ?? [] : [];
  const rlsCovered = verifying.rls_covered === true;
  const waitingSince = new Date(project.updated_at).toLocaleDateString();

  const handleApprove = useCallback(async () => {
    setActionLoading(true);
    try { await onApprove(); } finally { setActionLoading(false); }
  }, [onApprove]);

  const handleReject = useCallback(async () => {
    setActionLoading(true);
    try {
      await onReject(rejectReason.trim());
      setRejectMode(false);
      setRejectReason("");
    } finally {
      setActionLoading(false);
    }
  }, [onReject, rejectReason]);

  return (
    <div className="sf-security-panel" role="region" aria-label={t("review.title")}>
      <div className="sf-security-panel__header">
        <span className="sf-security-panel__title-icon" aria-hidden="true">⚠</span>
        <div>
          <p className="sf-security-panel__title">{t("review.title")}</p>
          <p className="sf-security-panel__subtitle">{t("review.subtitle")}</p>
          <p className="sf-security-panel__waiting">
            {t("review.waitingSince")}: <strong>{waitingSince}</strong>
          </p>
        </div>
      </div>

      {findings.length > 0 && (
        <div className="sf-security-panel__findings">
          <p className="sf-security-panel__findings-label">{t("review.findings")}</p>
          {findings.map((f, i) => (
            <div key={i} className={`sf-security-finding sf-security-finding--${f.severity}`}>
              <span className="sf-security-finding__icon" style={{ color: SEVERITY_COLOR[f.severity] }}>
                {SEVERITY_ICON[f.severity]}
              </span>
              <span className="sf-security-finding__area">{f.area}:</span>
              <span className="sf-security-finding__note">{f.note}</span>
            </div>
          ))}
        </div>
      )}

      <p className="sf-security-panel__rls">
        {rlsCovered ? t("review.rlsCovered") : t("review.rlsNotCovered")}
      </p>
      {!reportValid && <p role="alert">{t("review.incomplete")}</p>}

      {!rejectMode ? (
        <div className="sf-security-panel__actions">
          <button
            className="sf-btn sf-btn--approve"
            onClick={handleApprove}
            disabled={actionLoading || !reportValid}
          >
            {actionLoading ? t("review.approving") : t("review.approve")}
          </button>
          <button
            className="sf-btn sf-btn--ghost"
            onClick={() => setRejectMode(true)}
            disabled={actionLoading}
          >
            {t("review.reject")}
          </button>
        </div>
      ) : (
        <div className="sf-security-panel__reject-area">
          <label className="sf-security-panel__reason-label" htmlFor="sf-reject-reason">
            {t("review.rejectReason")}
          </label>
          <textarea
            id="sf-reject-reason"
            className="sf-security-panel__reason-textarea"
            rows={3}
            placeholder={t("review.rejectReasonPlaceholder")}
            value={rejectReason}
            onChange={e => setRejectReason(e.target.value)}
            disabled={actionLoading}
          />
          <div className="sf-security-panel__actions">
            <button
              className="sf-btn sf-btn--danger"
              onClick={handleReject}
              disabled={actionLoading}
            >
              {actionLoading ? t("review.rejecting") : t("review.confirmReject")}
            </button>
            <button
              className="sf-btn sf-btn--ghost"
              onClick={() => { setRejectMode(false); setRejectReason(""); }}
              disabled={actionLoading}
            >
              {t("review.cancel")}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

interface Props {
  project: FactoryProject;
  onResume: () => void;
  onDelete: () => void;
  onApprove: () => Promise<void>;
  onReject: (reason: string) => Promise<void>;
}

export function PipelineView({ project, onResume, onDelete, onApprove, onReject }: Props) {
  const { t } = useTranslation("saas-factory");

  const phases = PHASE_ORDER.map(phase => {
    const status = phaseStatus(phase, project);
    const output = record(project.checkpoint[phase]);
    return { phase, status, output };
  });

  const isLive          = savedInWorkspace(project);
  const isFailed        = project.phase === "FAILED";
  const isPendingReview = project.phase === "PENDING_REVIEW";

  return (
    <div className="sf-pipeline">
      <div className="sf-pipeline__idea">
        <span className="sf-pipeline__idea-label">{t("pipeline.idea")}</span>
        <p className="sf-pipeline__idea-text">{project.idea_text}</p>
      </div>

      <div className="sf-pipeline__phases">
        {phases.map(({ phase, status, output }) => (
          <PhaseCard
            key={phase}
            phase={phase}
            label={t(`phases.${phase}.label`)}
            description={t(`phases.${phase}.description`)}
            status={status}
            output={output}
          />
        ))}
      </div>

      {isPendingReview && (
        <SecurityReviewPanel
          project={project}
          onApprove={onApprove}
          onReject={onReject}
        />
      )}

      {isFailed && (
        <div className="sf-pipeline__error">
          <p className="sf-pipeline__error-msg">
            {t("pipeline.failedAt")} — {project.error_message}
          </p>
          <button className="sf-btn sf-btn--primary" onClick={onResume}>
            {t("pipeline.resume")}
          </button>
        </div>
      )}

      {project.phase === "LIVE" && !isLive && (
        <p role="status">{t("pipeline.saveUnconfirmed")}</p>
      )}
      {isLive && (
        <div className="sf-pipeline__live">
          <span className="sf-pipeline__live-badge">✦ {t("pipeline.live")}</span>
          <p className="sf-pipeline__live-sub">{t("pipeline.runtimeUnverified")}</p>
          {project.app_builder_app_id && (
            <p className="sf-pipeline__live-sub">
              {t("pipeline.appId")}: {project.app_builder_app_id}
            </p>
          )}
        </div>
      )}

      <button className="sf-btn sf-btn--ghost sf-btn--small" onClick={onDelete}
        disabled={!DELETE_ALLOWED.includes(project.phase)}>
        {t("pipeline.delete")}
      </button>
      {!DELETE_ALLOWED.includes(project.phase) && (
        <p role="status">{t("pipeline.deleteWhileRunning")}</p>
      )}
    </div>
  );
}
