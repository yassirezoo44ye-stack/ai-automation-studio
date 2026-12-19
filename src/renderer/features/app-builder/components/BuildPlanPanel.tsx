/**
 * BuildPlanPanel — shows an AI-generated build plan for user review.
 *
 * Rendered between "user submits prompt" and "build starts".
 * The user can Approve (triggers build) or request Modifications
 * (edits the plan text and re-generates, or just tweaks the prompt).
 *
 * All plan data comes from the real /api/build/plan backend response —
 * nothing here is mock or simulated.
 */
import { useId, useLayoutEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { BarrelButton } from "../../../shared/ui/BarrelButton";

export type BuildPlan = {
  name: string;
  description: string;
  tech_stack: { frontend?: string; backend?: string; database?: string };
  pages: string[];
  database_tables: string[];
  api_routes: string[];
  agents: string[];
  workflows: string[];
  integrations: string[];
  delivery_contract?: string;
  estimated_files: number;
  complexity: "simple" | "moderate" | "complex";
};

interface Props {
  plan: BuildPlan;
  prompt: string;
  onApprove: () => void;
  onModify: (newPrompt: string) => void;
  onDraftChange?: (newPrompt: string) => void;
  onCancel: (draft?: string) => void;
  isRefining: boolean;
  startedFresh?: boolean;
  reviewRequired?: boolean;
}

type PlanSection = {
  label: string;
  icon: string;
  items: string[];
  color: string;
  show: boolean;
};

const COMPLEXITY_COLOR = {
  simple: "var(--green)",
  moderate: "var(--yellow)",
  complex: "var(--accent)",
};

export function BuildPlanPanel({ plan, prompt, onApprove, onModify, onDraftChange, onCancel, isRefining, startedFresh = false, reviewRequired = startedFresh }: Props) {
  const { t } = useTranslation("appBuilder");
  const label = (key: string, legacy: string) => reviewRequired ? t(`review.${key}`) : legacy;
  const [editing, setEditing] = useState(false);
  const [editedPrompt, setEditedPrompt] = useState(prompt);

  const dialog = useRef<HTMLDialogElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const editor = useRef<HTMLTextAreaElement>(null);
  const titleId = useId();
  const editorId = useId();
  const cancelReview = () => onCancel(reviewRequired && editing ? editedPrompt : undefined);

  useLayoutEffect(() => {
    const node = dialog.current;
    if (!node) return;
    node.showModal();
    heading.current?.focus({ preventScroll: true });
    return () => { node.close(); };
  }, []);

  useLayoutEffect(() => {
    if (editing) editor.current?.focus();
  }, [editing]);

  const sections: PlanSection[] = [
    { label: label("sections.pages", "Pages"),      icon: "📄", items: plan.pages,           color: "var(--blue)",   show: plan.pages.length > 0 },
    { label: label("sections.database", "Database"),   icon: "🗄️",  items: plan.database_tables, color: "var(--teal)",   show: plan.database_tables.length > 0 },
    { label: label("sections.apiRoutes", "API Routes"), icon: "🔌", items: plan.api_routes,      color: "var(--accent)", show: plan.api_routes.length > 0 },
    { label: label("sections.agents", "Agents"),     icon: "🤖", items: plan.agents,          color: "var(--purple, var(--accent))", show: plan.agents.length > 0 },
    { label: label("sections.workflows", "Workflows"),  icon: "⚡", items: plan.workflows,       color: "var(--yellow)", show: plan.workflows.length > 0 },
    { label: label("sections.integrations", "Integrations"),icon:"🔗", items: plan.integrations,    color: "var(--green)",  show: plan.integrations.length > 0 },
  ].filter(s => s.show);

  return (
    <dialog
      ref={dialog}
      className="ab-review-dialog"
      aria-labelledby={titleId}
      onCancel={e => {
        e.preventDefault();
        if (!isRefining) cancelReview();
      }}
    >
      {/* Header */}
      <div style={{ display: "flex", alignItems: "flex-start", justifyContent: "space-between", marginBottom: 20 }}>
        <div style={{ minWidth: 0 }}>
          <h2 id={titleId} ref={heading} tabIndex={-1} style={{ fontSize: 13, fontWeight: 700, color: "var(--accent)", margin: "0 0 6px" }}>
            {label("title", "✦ AI Build Plan")}
          </h2>
          <div dir="auto" style={{ fontSize: 20, fontWeight: 800, color: "var(--t1)", letterSpacing: "-0.3px" }}>
            {plan.name}
          </div>
          <div dir="auto" style={{ fontSize: 13, color: "var(--t4)", marginTop: 4, lineHeight: 1.5 }}>
            {plan.description}
          </div>
        </div>
        <div style={{ display: "flex", flexDirection: "column", alignItems: "flex-end", gap: 6, marginInlineStart: 12, flexShrink: 0 }}>
          <span style={{
            fontSize: 10, fontWeight: 700, padding: "3px 10px", borderRadius: 99,
            background: `${COMPLEXITY_COLOR[plan.complexity ?? "moderate"]}18`,
            color: COMPLEXITY_COLOR[plan.complexity ?? "moderate"],
            border: `1px solid ${COMPLEXITY_COLOR[plan.complexity ?? "moderate"]}40`,
            textTransform: "capitalize",
          }}>
            {label(`complexity.${plan.complexity}`, plan.complexity)}
          </span>
          <span style={{ fontSize: 10, color: "var(--t5)", fontWeight: 500 }}>
            {reviewRequired ? t("review.estimatedFiles", { count: plan.estimated_files }) : `~${plan.estimated_files} files`}
          </span>
        </div>
      </div>

      {/* Tech stack badges */}
      {plan.tech_stack && (
        <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginBottom: 20 }}>
          {Object.entries(plan.tech_stack).map(([role, tech]) => tech && (
            <span key={role} style={{
              fontSize: 11, fontWeight: 600, padding: "3px 10px", borderRadius: 6,
              background: "var(--bg-card)", border: "1px solid var(--b1)", color: "var(--t3)",
            }}>
              {tech === "none" && (role === "frontend" || role === "backend" || role === "database")
                ? t(`review.noTechnology.${role}`) : tech}
            </span>
          ))}
        </div>
      )}

      {/* Plan tree */}
      <div style={{
        background: "var(--bg-base)", borderRadius: 12,
        border: "1px solid var(--b1)", padding: "16px 20px", marginBottom: 20,
      }}>
        <div style={{ fontSize: 11, fontWeight: 700, color: "var(--t4)", textTransform: "uppercase", letterSpacing: "0.08em", marginBottom: 12 }}>
          {label("detailsTitle", "Build Plan")}
        </div>
        <div style={{ fontFamily: "monospace", fontSize: 12 }}>
          <div style={{ color: "var(--t2)", fontWeight: 600, marginBottom: 4 }}>
            {plan.name}
          </div>
          {sections.map((s, si) => (
            <div key={s.label} style={{ marginInlineStart: 8 }}>
              <div style={{ display: "flex", alignItems: "flex-start", gap: 8, marginBottom: 3 }}>
                <span aria-hidden="true" style={{ color: "var(--t5)", minWidth: 20, flexShrink: 0 }}>
                  {si === sections.length - 1 ? "└──" : "├──"}
                </span>
                <span style={{ color: s.color, fontWeight: 600 }}><span aria-hidden="true">{s.icon}</span> {s.label}</span>
              </div>
              {s.items.map((item, ii) => (
                <div key={ii} style={{ display: "flex", alignItems: "flex-start", gap: 8, marginBottom: 2, marginInlineStart: 16 }}>
                  <span aria-hidden="true" style={{ color: "var(--t5)", minWidth: 20, flexShrink: 0 }}>
                    {ii === s.items.length - 1 ? "└─" : "├─"}
                  </span>
                  <span dir="auto" style={{ color: "var(--t3)", minWidth: 0, lineHeight: 1.4, fontFamily: "inherit", fontSize: 12 }}>{item}</span>
                </div>
              ))}
            </div>
          ))}
        </div>
      </div>

      {/* Modify prompt */}
      {editing && (
        <div style={{ marginBottom: 16 }}>
          <label htmlFor={editorId} style={{ display: "block", fontSize: 13, fontWeight: 600, color: "var(--t3)", marginBottom: 6 }}>
            {label("modifyHint", "Modify your prompt — the plan will be regenerated")}
          </label>
          <textarea
            id={editorId}
            ref={editor}
            value={editedPrompt}
            onChange={e => {
              const value = e.target.value;
              setEditedPrompt(value);
              onDraftChange?.(value);
            }}
            rows={3}
            style={{
              width: "100%", padding: "10px 12px", fontSize: 13, lineHeight: 1.6,
              borderRadius: 8, border: "1px solid var(--accent)",
              background: "var(--bg-card)", color: "var(--t1)", resize: "vertical",
              fontFamily: "inherit", boxSizing: "border-box",
            }}
          />
        </div>
      )}

      {/* Actions */}
      {startedFresh && <p className="ab-entry-hint" style={{ marginBlock: "0 12px" }}>{t("review.approvalHint")}</p>}
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
        <button
          onClick={cancelReview}
          disabled={isRefining}
          style={{
            minHeight: 44, padding: "9px 16px", borderRadius: 10, border: "1px solid var(--b1)",
            background: "transparent", color: "var(--t4)", fontSize: 13,
            cursor: "pointer", fontWeight: 500,
          }}
        >
          {label("cancel", "Cancel")}
        </button>
        {!editing ? (
          <button
            onClick={() => setEditing(true)}
            disabled={isRefining}
            style={{
              flex: 1, minHeight: 44, padding: "9px 10px", borderRadius: 10, border: "1px solid var(--b2)",
              background: "transparent", color: "var(--t2)", fontSize: 13,
              cursor: "pointer", fontWeight: 500, transition: "border-color 0.12s",
            }}
            onMouseEnter={e => (e.currentTarget.style.borderColor = "var(--accent)")}
            onMouseLeave={e => (e.currentTarget.style.borderColor = "var(--b2)")}
          >
            {label("modify", "Modify Plan")}
          </button>
        ) : (
          <button
            onClick={() => { setEditing(false); onModify(editedPrompt); }}
            disabled={isRefining || !editedPrompt.trim()}
            style={{
              flex: 1, minHeight: 44, padding: "9px 10px", borderRadius: 10,
              border: "1px solid var(--b2)",
              background: "var(--bg-card)",
              color: isRefining ? "var(--t5)" : "var(--t2)", fontSize: 13,
              cursor: isRefining ? "not-allowed" : "pointer", fontWeight: 500,
            }}
          >
            {isRefining ? label("regenerating", "Regenerating…") : label("regenerate", "Regenerate Plan")}
          </button>
        )}
        {reviewRequired ? (
          <BarrelButton
            className="ab-review-primary"
            emoji="🚀"
            onClick={onApprove}
            disabled={isRefining || editing}
            style={{ padding: "9px 16px", font: "inherit", fontWeight: 700, cursor: "pointer" }}
          >
            {t("review.approve")}
          </BarrelButton>
        ) : <button
          onClick={onApprove}
          disabled={isRefining}
          style={{
            flex: 1, minHeight: 44, padding: "9px 0", borderRadius: 10, border: "none",
            background: isRefining
              ? "var(--bg-card)"
              : "linear-gradient(135deg, var(--accent) 0%, var(--teal) 100%)",
            color: isRefining ? "var(--t5)" : "white",
            fontSize: 13, cursor: isRefining ? "not-allowed" : "pointer",
            fontWeight: 700, boxShadow: isRefining ? "none" : "0 2px 12px rgba(110,50,224,0.35)",
            transition: "all 0.12s",
          }}
        >
          ✓ Approve Plan
        </button>}
      </div>
    </dialog>
  );
}
