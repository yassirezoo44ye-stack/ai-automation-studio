import { WorkspaceDetails } from "../../shared/ui/WorkspaceDetails";
import { SecondaryActions } from "../../shared/ui/SecondaryActions";
import { useFlowSkill } from "../../shared/hooks/useFlowSkill";
import { FlowSkillSelect } from "../../shared/ui/FlowSkillSelect";
import { useState, useEffect, useCallback, useRef } from "react";
import { useTranslation } from "react-i18next";
import { useAppContext } from "../../contexts/app";
import { agentOsApi } from "./api";
import { apiFetch } from "../../utils/api";
import { useToast } from "../../contexts/toast";
import { GoldButton, GlassCard } from "../../shared/ui/gold";
import { useAgentLiveness } from "../../shared/hooks/useAgentLiveness";
import { useOrg } from "../../contexts/OrgContext";
import { AgentAvatar } from "../../shared/ui/AgentAvatar";
import { useAgentOSData } from "./useAgentOSData";
import { useAgentRunSteps } from "../../shared/hooks/useAgentRunSteps";
import type { AgentResult, AgentInfo, MemoryRecord, SystemStatus, Suggestion, DeliberationBid } from "./api";

// ── Layout-only styles (no shared primitive fits these — page chrome and the
// underline tab-bar, both already fully token-based) ───────────────────────
const S = {
  page: {
    display: "flex", flexDirection: "column" as const,
    height: "100%", overflow: "hidden",
    background: "var(--bg-base)", color: "var(--t1)",
  },
  header: {
    padding: "20px 24px 0",
    borderBottom: "1px solid var(--border)",
    background: "var(--bg-surface)",
    flexShrink: 0,
  },
  headerTop: {
    display: "flex", alignItems: "center", gap: 12, marginBottom: 16,
  },
  title: {
    fontSize: 20, fontWeight: 700, letterSpacing: "-0.3px",
    background: "linear-gradient(135deg, var(--accent), var(--accent-2))",
    WebkitBackgroundClip: "text", WebkitTextFillColor: "transparent",
  },
  tabs: {
    display: "flex", gap: 0, marginBottom: -1,
  },
  tab: (active: boolean) => ({
    padding: "8px 16px", fontSize: 13, fontWeight: 500,
    cursor: "pointer", border: "none", background: "transparent",
    color: active ? "var(--accent)" : "var(--t3)",
    borderBottom: active ? "2px solid var(--accent)" : "2px solid transparent",
    transition: "color .15s",
  }),
  body: {
    flex: 1, overflow: "auto", padding: 24,
    display: "grid", gridTemplateColumns: "1fr", gap: 20,
  },
  cardHeader: {
    display: "flex", alignItems: "center", justifyContent: "space-between",
    marginBottom: 14, fontSize: 13, fontWeight: 600, color: "var(--t2)",
  },
  row: {
    display: "flex", gap: 8, alignItems: "center",
  },
  mono: {
    fontFamily: "var(--font-mono)", fontSize: 12,
    color: "var(--t2)",
  },
};

// ── Sub-components ────────────────────────────────────────────────────────────

function StatPill({ label, value, color = "var(--accent)" }: { label: string; value: string | number; color?: string }) {
  return (
    <div style={{ textAlign: "center" }}>
      <div style={{ fontSize: 22, fontWeight: 700, color }}>{value}</div>
      <div style={{ fontSize: 11, color: "var(--t3)", marginTop: 2 }}>{label}</div>
    </div>
  );
}

function SuccessBar({ rate, height = 6 }: { rate: number; height?: number }) {
  const color = rate >= 0.8 ? "var(--green)" : rate >= 0.5 ? "var(--yellow)" : "var(--red)";
  return (
    <div style={{ background: "var(--bg-base)", borderRadius: 99, height, overflow: "hidden", flex: 1 }}>
      <div style={{ height: "100%", width: `${rate * 100}%`, background: color, borderRadius: 99, transition: "width .4s" }} />
    </div>
  );
}

// ── Runtime error helpers ─────────────────────────────────────────────────────

/**
 * Returns true if this failure is a "no runtime detected" error — either the
 * early workspace check in run_agent.py (error_code: EMPTY_WORKSPACE) or the
 * engine-level fallback (message contains "Runtime" and "not supported").
 */
function isRuntimeError(result: AgentResult): boolean {
  const code = result.data?.error_code as string | undefined;
  if (code === "EMPTY_WORKSPACE") return true;
  const err = result.error ?? "";
  return (
    err.includes("not recognisable source files") ||
    err.includes("Runtime '") ||
    (err.includes("runtime") && err.includes("not supported"))
  );
}

function isEmptyWorkspaceError(result: AgentResult): boolean {
  return (result.data?.error_code as string | undefined) === "EMPTY_WORKSPACE";
}

// ── Runtime Error Card ────────────────────────────────────────────────────────

function RuntimeErrorCard({ result, onRetry }: { result: AgentResult; onRetry: () => void }) {
  const { t } = useTranslation("agentos");
  const empty = isEmptyWorkspaceError(result);
  const title = empty
    ? t("errors.emptyWorkspace.title")
    : t("errors.runtimeNotSupported.title");
  const detail = empty
    ? t("errors.emptyWorkspace.detail")
    : t("errors.runtimeNotSupported.detail");

  return (
    <GlassCard lift={false} style={{
      marginTop: 12,
      background: "var(--red-dim)",
      border: "1px solid var(--red)",
    }}>
      {/* Header */}
      <div style={{ display: "flex", gap: 10, alignItems: "center", marginBottom: 10 }}>
        <span style={{
          width: 32, height: 32, borderRadius: 8, flexShrink: 0,
          background: "var(--red)", color: "#fff",
          display: "flex", alignItems: "center", justifyContent: "center",
          fontSize: 16,
        }}>✗</span>
        <div>
          <div style={{ fontSize: 13, fontWeight: 700, color: "var(--red)" }}>{title}</div>
          <div style={{ fontSize: 11, color: "var(--t3)", marginTop: 2 }}>
            {result.agent} · {result.duration_ms.toFixed(0)}ms
          </div>
        </div>
      </div>

      {/* Detail */}
      <div style={{
        padding: "10px 12px", borderRadius: 8,
        background: "var(--bg-base)", border: "1px solid var(--border)",
        marginBottom: 12,
      }}>
        <div style={{ fontSize: 13, color: "var(--t1)", marginBottom: 6 }}>{detail}</div>
        {empty && (
          <>
            <div style={{ fontSize: 12, color: "var(--t2)", marginBottom: 4 }}>
              {t("errors.emptyWorkspace.guidance")}
            </div>
            <div style={{
              fontSize: 11, color: "var(--t3)",
              fontFamily: "var(--font-mono)", marginTop: 6,
            }}>
              {t("errors.emptyWorkspace.supportedTypes")}
            </div>
          </>
        )}
      </div>

      {/* Actions */}
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap" as const }}>
        <GoldButton onClick={onRetry} style={{ padding: "6px 16px", fontSize: 12 }}>
          {t(empty ? "errors.emptyWorkspace.retryButton" : "errors.runtimeNotSupported.retryButton")}
        </GoldButton>
      </div>
    </GlassCard>
  );
}

// ── Result Box ────────────────────────────────────────────────────────────────

function ResultBox({ result, onRetry }: { result: AgentResult; onRetry?: () => void }) {
  const { t } = useTranslation("agentos");
  const toast = useToast();
  const border = result.success ? "var(--green)" : "var(--red)";
  const deliverableId    = result.data?.deliverable_id as string | undefined;
  const deliverableLabel = (result.data?.deliverable_label as string | undefined) ?? deliverableId;
  const collaborator = result.data?.collaborator as { agent: string; result: AgentResult } | undefined;

  const download = useCallback(async () => {
    if (!deliverableId) return;
    try {
      await agentOsApi.downloadDeliverable(deliverableId, deliverableLabel ?? deliverableId);
    } catch (e: unknown) {
      toast(t("terminal.deliverable.downloadFailed", { error: String(e) }), "err");
    }
  }, [deliverableId, deliverableLabel, toast, t]);

  // Show structured, actionable UI for runtime / workspace errors instead of
  // the raw backend error text.
  if (!result.success && isRuntimeError(result)) {
    return <RuntimeErrorCard result={result} onRetry={onRetry ?? (() => {})} />;
  }

  return (
    <GlassCard lift={false} style={{ marginTop: 12, background: result.success ? "var(--green-dim)" : "var(--red-dim)", border: `1px solid ${border}` }}>
      <div style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 6 }}>
        <span style={{ color: border, fontWeight: 700, fontSize: 13 }}>{result.success ? "✓" : "✗"} {result.agent}</span>
        <span style={{ color: "var(--t3)", fontSize: 11 }}>{result.duration_ms.toFixed(0)}ms</span>
      </div>
      <pre style={{ ...S.mono, whiteSpace: "pre-wrap", margin: 0, color: "var(--t1)" }}>{result.output}</pre>
      {deliverableId && (
        <GoldButton variant="primary" onClick={download} style={{ marginTop: 10, padding: "6px 14px", fontSize: 12 }}>
          {t("terminal.deliverable.download", { name: deliverableLabel })}
        </GoldButton>
      )}
      {collaborator && (
        <div style={{ marginTop: 12, paddingTop: 10, borderTop: "1px solid var(--border)" }}>
          <div style={{ fontSize: 11, fontWeight: 700, color: "var(--t3)", textTransform: "uppercase", letterSpacing: "0.6px", marginBottom: 6 }}>
            {t("terminal.collaborator.title", { agent: collaborator.agent })}
          </div>
          <pre style={{ ...S.mono, whiteSpace: "pre-wrap", margin: 0, color: "var(--t2)" }}>{collaborator.result.output}</pre>
        </div>
      )}
    </GlassCard>
  );
}

// ── Command Terminal ──────────────────────────────────────────────────────────

const STEP_ICONS: Record<string, string> = {
  info: "•", terminal: "▶", success: "✓", error: "✗", warning: "⚠",
};

function CommandTerminal({ onResult }: { onResult: (r: AgentResult) => void }) {
  const { t } = useTranslation("agentos");
  // URL-based identity (set when user navigates to /project/:id/:workspace)
  const { activeProjectId: urlProjectId } = useAppContext();
  const skillSelection = useFlowSkill();
  const [input, setInput]           = useState("");
  const [loading, setLoading]       = useState(false);
  const [mode, setMode]             = useState<"run" | "deliberate" | "plan">("run");
  const [delib, setDelib]           = useState<{ bids: DeliberationBid[]; winner: string } | null>(null);
  const [activeRunId, setActiveRunId] = useState<string | null>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const { steps } = useAgentRunSteps(activeRunId);
  const stepsEndRef = useRef<HTMLDivElement>(null);

  // Active project — URL identity takes precedence; fall back to sessionStorage
  // (written by AppBuilderPage on project create) for legacy paths.
  const [ssProjectId, setSsProjectId] = useState<string | null>(
    () => sessionStorage.getItem("flow_active_project"),
  );
  const activeProjectId = urlProjectId ?? ssProjectId;

  // Keep the sessionStorage mirror in sync if another tab updates it
  useEffect(() => {
    const sync = () => setSsProjectId(sessionStorage.getItem("flow_active_project"));
    window.addEventListener("storage", sync);
    return () => window.removeEventListener("storage", sync);
  }, []);

  useEffect(() => {
    stepsEndRef.current?.scrollIntoView({ block: "nearest" });
  }, [steps]);

  const submit = useCallback(async () => {
    const val = input.trim();
    if (!val || loading) return;
    setLoading(true);
    setDelib(null);
    // Always pass the currently active project so that the `run` agent
    // (and any other project-scoped agent) has the project context it needs.
    // URL-based identity takes precedence; fall back to sessionStorage for legacy paths.
    const projectId = activeProjectId ?? sessionStorage.getItem("flow_active_project") ?? undefined;
    try {
      if (mode === "deliberate") {
        const runId = crypto.randomUUID();
        setActiveRunId(runId);
        const res = await agentOsApi.deliberate(val, runId, projectId);
        setDelib({ bids: res.deliberation.bids, winner: res.deliberation.winner });
        onResult(res.result);
      } else if (mode === "plan") {
        const runId = crypto.randomUUID();
        setActiveRunId(runId);
        const res = await agentOsApi.plan(val, runId, projectId);
        onResult({
          agent: "plan", success: res.success, output: res.plan.join(" → "),
          data: { results: res.results }, duration_ms: 0,
        });
      } else {
        const runId = crypto.randomUUID();
        setActiveRunId(runId);
        const res = await agentOsApi.run(val, undefined, runId, projectId, skillSelection.skillId || undefined);
        onResult(res);
      }
    } catch (e: unknown) {
      onResult({ agent: "error", success: false, output: String(e), data: {}, duration_ms: 0, error: String(e) });
    }
    setLoading(false);
    setInput("");
  }, [input, mode, loading, onResult, activeProjectId, skillSelection.skillId]);

  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); submit(); }
  };

  return (
    <GlassCard lift={false}>
      <div style={S.cardHeader}>
        <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
          <span>{t("terminal.title")}</span>
          {activeProjectId ? (
            <span style={{ fontSize: 10, color: "var(--green)", fontFamily: "var(--font-mono)" }}>
              project: {activeProjectId.slice(0, 8)}…
            </span>
          ) : (
            <span style={{ fontSize: 10, color: "var(--yellow)", fontFamily: "var(--font-mono)" }}>
              {t("terminal.noProject", { defaultValue: "no active project — open App Builder first" })}
            </span>
          )}
        </div>
        <div style={S.row}>
          {(["run", "deliberate", "plan"] as const).map(m => (
            <GoldButton key={m} variant={mode === m ? "primary" : "ghost"} onClick={() => setMode(m)} style={{ padding: "5px 12px", fontSize: 12 }}>
              {t(`terminal.modes.${m}`)}
            </GoldButton>
          ))}
        </div>
      </div>
      {mode === "run" && <FlowSkillSelect selection={skillSelection} />}
      <div style={S.row}>
        <textarea
          ref={inputRef}
          value={input}
          onChange={e => setInput(e.target.value)}
          onKeyDown={onKey}
          placeholder={t(`terminal.placeholder.${mode}`)}
          className="g-input"
          style={{ minHeight: 60, resize: "vertical" }}
          autoFocus
        />
        <GoldButton onClick={submit} disabled={loading}>
          {loading ? t("terminal.running") : t("terminal.runButton")}
        </GoldButton>
      </div>
      {(mode === "run" || mode === "plan" || mode === "deliberate") && loading && (
        <div style={{
          marginTop: 14, padding: "10px 12px", borderRadius: 8,
          background: "var(--bg-base)", border: "1px solid var(--border)",
          maxHeight: 180, overflowY: "auto",
        }}>
          <div style={{ fontSize: 11, fontWeight: 700, color: "var(--t3)", textTransform: "uppercase", letterSpacing: "0.8px", marginBottom: 8 }}>
            {t("terminal.liveSteps.title")}
          </div>
          {steps.length === 0 ? (
            <div style={{ ...S.mono, color: "var(--t3)" }}>{t("terminal.liveSteps.waiting")}</div>
          ) : (
            steps.map((s, i) => (
              <div key={i} style={{ display: "flex", gap: 8, alignItems: "baseline", marginBottom: 4 }}>
                <span style={{ color: "var(--accent)", fontSize: 12, flexShrink: 0 }}>
                  {STEP_ICONS[s.kind] ?? STEP_ICONS.info}
                </span>
                <span style={{ ...S.mono, color: "var(--t1)" }}>{s.step}</span>
              </div>
            ))
          )}
          <div ref={stepsEndRef} />
        </div>
      )}

      {mode === "deliberate" && delib && (
        <div style={{ marginTop: 14 }}>
          <div style={{ fontSize: 12, color: "var(--t3)", marginBottom: 8 }}>{t("terminal.agentVotes")}</div>
          {delib.bids.slice(0, 5).map(b => (
            <div key={b.agent} style={{ display: "flex", gap: 10, alignItems: "center", marginBottom: 6 }}>
              <span style={{ width: 90, fontSize: 12, fontWeight: b.agent === delib.winner ? 700 : 400,
                             color: b.agent === delib.winner ? "var(--accent)" : "var(--t2)" }}>
                {b.agent === delib.winner ? "▶ " : "  "}{b.agent}
              </span>
              <SuccessBar rate={b.score} height={8} />
              <span style={{ fontSize: 11, color: "var(--t3)", width: 36 }}>{(b.score * 100).toFixed(0)}%</span>
            </div>
          ))}
        </div>
      )}

      {/* Quick examples */}
      <WorkspaceDetails kind="examples">
<div style={{ marginTop: 12, display: "flex", flexWrap: "wrap" as const, gap: 6 }}>
        {["help", "status", "analyze agents", "evolve analyze", "build ."].map(ex => (
          <GoldButton key={ex} variant="ghost" onClick={() => setInput(ex)} style={{ padding: "4px 10px", fontSize: 11 }}>
            {ex}
          </GoldButton>
        ))}
        {/* run example — shows active project id if known */}
        <GoldButton
          variant="ghost"
          onClick={() => setInput(activeProjectId ? `run --project=${activeProjectId}` : "run")}
          style={{ padding: "4px 10px", fontSize: 11 }}
        >
          {activeProjectId ? `run (active project)` : "run"}
        </GoldButton>
      </div>
</WorkspaceDetails>
    </GlassCard>
  );
}

// ── Agent Grid ────────────────────────────────────────────────────────────────

function AgentGrid({ agents, isRunning }: { agents: AgentInfo[]; isRunning: (name: string) => boolean }) {
  const { t } = useTranslation("agentos");
  const groups: Record<string, AgentInfo[]> = {};
  for (const a of agents) groups[a.group] = [...(groups[a.group] ?? []), a];

  return (
    <GlassCard lift={false}>
      <div style={S.cardHeader}>
        <span>{t("agentGrid.title", { count: agents.length })}</span>
      </div>
      {agents.length === 0 && <p>{t("inventory.empty")}</p>}
      {Object.entries(groups).map(([group, items]) => (
        <div key={group} style={{ marginBottom: 16 }}>
          <div style={{ fontSize: 11, fontWeight: 700, color: "var(--t3)", textTransform: "uppercase", letterSpacing: "0.8px", marginBottom: 8 }}>
            {group}
          </div>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(220px, 1fr))", gap: 8 }}>
            {items.map(a => {
              const rateKind = a.stats.success_rate >= 0.8 ? "green" : a.stats.success_rate >= 0.5 ? "yellow" : "red";
              const running = isRunning(a.name);
              const statusLabel = running
                ? t("agentGrid.running")
                : a.stats.call_count > 0
                  ? t("agentGrid.idle", { defaultValue: "Idle" })
                  : t("agentGrid.ready", { defaultValue: "Ready" });
              return (
                <div
                  key={a.id ?? a.name}
                  className={`agent-card${running ? " agent-card--running" : ""}`}
                >
                  <div className="agent-card__header">
                    <span aria-hidden="true"><AgentAvatar name={a.name} avatar={a.avatar ?? undefined} size={32} /></span>
                    <span className={`agent-card__dot ${running ? "agent-card__dot--running" : "agent-card__dot--idle"}`} />
                    <span className="agent-card__name">{a.name}</span>
                    {running
                      ? <span className="badge badge-purple">{t("agentGrid.running")}</span>
                      : a.stats.call_count > 0
                        ? <span className={`badge badge-${rateKind}`}>{(a.stats.success_rate * 100).toFixed(0)}%</span>
                        : null
                    }
                  </div>
                  <div className="agent-card__desc">{a.description}</div>
                  <div className="agent-card__meta">
                    <span style={{ color: running ? "var(--green)" : "var(--t4)", fontWeight: 600 }}>
                      {statusLabel}
                    </span>
                    {a.stats.call_count > 0 && (
                      <>
                        <span>·</span>
                        <span>{a.stats.call_count} {t("agentGrid.runs", { defaultValue: "runs" })}</span>
                        <span>·</span>
                        <span>{a.stats.avg_ms.toFixed(0)}ms</span>
                      </>
                    )}
                  </div>
                  {a.stats.call_count > 0 && (
                    <div style={{ marginTop: 6, display: "flex", gap: 6, alignItems: "center" }}>
                      <SuccessBar rate={a.stats.success_rate} />
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      ))}
    </GlassCard>
  );
}

// ── Execution Log ─────────────────────────────────────────────────────────────

function ExecutionLog({ records }: { records: MemoryRecord[] }) {
  const { t } = useTranslation("agentos");
  return (
    <GlassCard lift={false}>
      <div style={S.cardHeader}>
        <span>{t("executionLog.title", { count: records.length })}</span>
      </div>
      <div style={{ maxHeight: 320, overflowY: "auto" }}>
        {records.length === 0 ? (
          <div style={{ color: "var(--t3)", fontSize: 13, textAlign: "center", padding: "20px 0" }}>
            {t("executionLog.empty")}
          </div>
        ) : records.map((r, i) => (
          <div key={i} style={{
            display: "flex", gap: 10, alignItems: "flex-start",
            padding: "7px 0", borderBottom: i < records.length - 1 ? "1px solid var(--border)" : "none",
          }}>
            <span style={{ color: r.success ? "var(--green)" : "var(--red)", fontSize: 14, flexShrink: 0, marginTop: 1 }}>
              {r.success ? "✓" : "✗"}
            </span>
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                <span style={{ fontSize: 12, fontWeight: 600, color: "var(--accent)" }}>{r.agent}</span>
                <span style={{ fontSize: 11, color: "var(--t3)" }}>
                  {new Date(r.timestamp * 1000).toLocaleTimeString()}
                </span>
                <span style={{ fontSize: 11, color: "var(--t3)" }}>{r.duration_ms.toFixed(0)}ms</span>
              </div>
              <div style={{ fontSize: 12, color: "var(--t2)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" as const }}>
                {r.input}
              </div>
              {r.error && <div style={{ fontSize: 11, color: "var(--red)" }}>{r.error}</div>}
            </div>
          </div>
        ))}
      </div>
    </GlassCard>
  );
}

// ── Evolution Panel ───────────────────────────────────────────────────────────

function EvolutionPanel({
  status, suggestions, onEvolve, onSuggest, onGenerate,
}: {
  status: SystemStatus | null;
  suggestions: Suggestion[];
  onEvolve: () => Promise<void>;
  onSuggest: () => Promise<void>;
  onGenerate: (desc: string) => Promise<void>;
}) {
  const { t } = useTranslation("agentos");
  const toast = useToast();
  const [genDesc, setGenDesc]   = useState("");
  const [loading, setLoading]   = useState<string | null>(null);

  const run = async (key: string, fn: () => Promise<void>) => {
    setLoading(key);
    try { await fn(); }
    catch { toast(t("inventory.actionFailed"), "err"); }
    finally { setLoading(null); }
  };

  return (
    <GlassCard lift={false}>
      <div style={S.cardHeader}>
        <span>{t("evolutionPanel.title")}</span>
        <div style={S.row}>
          <GoldButton onClick={() => run("evolve", onEvolve)} disabled={loading === "evolve"}>
            {loading === "evolve" ? t("evolutionPanel.evolving") : t("evolutionPanel.evolveButton")}
          </GoldButton>
          <SecondaryActions>
<GoldButton variant="ghost" onClick={() => run("suggest", onSuggest)} disabled={loading === "suggest"}>
            {loading === "suggest" ? t("evolutionPanel.suggesting") : t("evolutionPanel.suggestButton")}
          </GoldButton>
</SecondaryActions>
        </div>
      </div>
      {/* Stats row */}
      {status && (
        <div style={{ display: "flex", gap: 24, marginBottom: 16, flexWrap: "wrap" as const }}>
          <StatPill label={t("evolutionPanel.stats.agents")}     value={status.agents} />
          <StatPill label={t("evolutionPanel.stats.executions")} value={status.memory_count} />
          <StatPill label={t("evolutionPanel.stats.loopTicks")} value={status.loop_stats?.tick_count ?? 0} color="var(--accent)" />
          <StatPill label={t("evolutionPanel.stats.evolutions")} value={status.loop_stats?.evolution_cycles ?? 0} color="var(--yellow)" />
          <StatPill label={t("evolutionPanel.stats.llm")} value={status.llm_available ? "✓" : "✗"}
                    color={status.llm_available ? "var(--green)" : "var(--red)"} />
        </div>
      )}

      {/* Suggestions */}
      {suggestions.length > 0 && (
        <div style={{ marginBottom: 14 }}>
          <div style={{ fontSize: 12, fontWeight: 600, color: "var(--t3)", marginBottom: 8 }}>
            {t("evolutionPanel.suggestedImprovements")}
          </div>
          {suggestions.map(s => {
            const priorityKind = s.priority >= 0.7 ? "red" : s.priority >= 0.4 ? "yellow" : "green";
            return (
              <div key={s.index} style={{
                display: "flex", gap: 10, alignItems: "center",
                padding: "7px 10px", marginBottom: 4,
                background: "var(--bg-base)", borderRadius: 8,
                border: `1px solid ${s.implemented ? "var(--green)" : "var(--border)"}`,
              }}>
                <span style={{ fontSize: 11, color: s.implemented ? "var(--green)" : "var(--accent)", fontWeight: 700 }}>
                  [{s.index}]
                </span>
                <div style={{ flex: 1 }}>
                  <div style={{ fontSize: 13, fontWeight: 500 }}>{s.title}</div>
                  <div style={{ fontSize: 11, color: "var(--t3)" }}>{s.description}</div>
                </div>
                <span className={`badge badge-${priorityKind}`}>{(s.priority * 100).toFixed(0)}%</span>
                {!s.implemented && (
                  <span style={{ fontSize: 11, color: "var(--t3)" }}>{s.agent_name}</span>
                )}
              </div>
            );
          })}
        </div>
      )}

      {/* Generate agent */}
      <div>
        <div style={{ fontSize: 12, fontWeight: 600, color: "var(--t3)", marginBottom: 8 }}>
          {t("evolutionPanel.generateAgent")}
        </div>
        <div style={S.row}>
          <input
            value={genDesc}
            onChange={e => setGenDesc(e.target.value)}
            onKeyDown={e => e.key === "Enter" && genDesc.trim() && run("gen", () => onGenerate(genDesc))}
            placeholder={t("evolutionPanel.generatePlaceholder")}
            className="g-input"
          />
          <GoldButton
            onClick={() => genDesc.trim() && run("gen", () => onGenerate(genDesc).then(() => setGenDesc("")))}
            disabled={loading === "gen" || !genDesc.trim()}
          >
            {loading === "gen" ? t("evolutionPanel.generating") : t("evolutionPanel.generateButton")}
          </GoldButton>
        </div>
      </div>
    </GlassCard>
  );
}

// ── Performance Panel ─────────────────────────────────────────────────────────

type PerfData = Awaited<ReturnType<typeof agentOsApi.performance>>;

function PerformancePanel({ stats }: { stats: PerfData | null }) {
  const { t } = useTranslation("agentos");
  const agentStats = stats?.agent_stats ?? [];
  const errorRate  = stats?.global_error_rate ?? 0;
  const underperf  = stats?.underperforming_agents ?? [];

  if (!agentStats.length) return (
    <GlassCard lift={false}>
      <div style={S.cardHeader}><span>{t("performancePanel.title")}</span></div>
      <p style={{ color: "var(--t3)", fontSize: 13, textAlign: "center", padding: "16px 0" }}>
        {t("performancePanel.empty")}
      </p>
    </GlassCard>
  );

  const errorKind = errorRate > 0.3 ? "red" : errorRate > 0.1 ? "yellow" : "green";

  return (
    <GlassCard lift={false}>
      <div style={S.cardHeader}>
        <span>{t("performancePanel.title")}</span>
        <span className={`badge badge-${errorKind}`}>{t("performancePanel.errorRate", { pct: (errorRate * 100).toFixed(0) })}</span>
      </div>
      {underperf.length > 0 && (
        <div style={{ marginBottom: 12, padding: "8px 12px", borderRadius: 8,
                      background: "var(--red-dim)", border: "1px solid var(--red)" }}>
          <span style={{ fontSize: 12, color: "var(--red)", fontWeight: 600 }}>
            {t("performancePanel.underperforming", { names: underperf.join(", ") })}
          </span>
        </div>
      )}
      {agentStats.map(s => (
        <div key={s.name} style={{ display: "flex", gap: 10, alignItems: "center", marginBottom: 8 }}>
          <span style={{ width: 80, fontSize: 12, fontWeight: 500, flexShrink: 0 }}>{s.name}</span>
          <SuccessBar rate={s.success_rate} />
          <span style={{ fontSize: 11, color: "var(--t3)", width: 32, flexShrink: 0 }}>
            {(s.success_rate * 100).toFixed(0)}%
          </span>
          <span style={{ fontSize: 11, color: "var(--t3)", width: 52, flexShrink: 0 }}>
            {s.call_count} calls
          </span>
          <span style={{ fontSize: 11, color: "var(--t3)", width: 48, flexShrink: 0 }}>
            {s.avg_ms.toFixed(0)}ms
          </span>
        </div>
      ))}
    </GlassCard>
  );
}

// ── Main Page ─────────────────────────────────────────────────────────────────

type Tab = "terminal" | "agents" | "memory" | "evolution" | "performance" | "jobs";

export function AgentOSPage() {
  const { currentOrgId } = useOrg();
  const scope = currentOrgId ?? "personal";
  return <AgentOSWorkspace key={scope} scope={scope} />;
}

function LoadNotice({ loading, error, retry }: { loading: boolean; error: boolean; retry: () => void }) {
  const { t } = useTranslation("agentos");
  if (error) return <div role="alert"><p>{t("inventory.loadFailed")}</p>
    <GoldButton variant="ghost" onClick={retry}>{t("inventory.retry")}</GoldButton></div>;
  if (loading) return <p role="status">{t("inventory.loading")}</p>;
  return null;
}

function AgentOSWorkspace({ scope }: { scope: string }) {
  const { t } = useTranslation("agentos");
  const { activeProjectId: _activeProjectId } = useAppContext();
  const toast = useToast();
  const [tab, setTab]               = useState<Tab>("terminal");
  const [results, setResults]       = useState<AgentResult[]>([]);
  const data = useAgentOSData(scope);
  const agents = data.agents.items;
  const records = data.memory.items;
  const status = data.status.items[0] ?? null;
  const perfData = data.performance.items[0] ?? null;
  const [suggestionOverride, setSuggestionOverride] = useState<Suggestion[] | null>(null);
  const suggestions = suggestionOverride ?? status?.suggestions ?? [];
  // Ref to the CommandTerminal container — used by the retry button on
  // RuntimeErrorCard to scroll back to the terminal so the user can re-run.
  const terminalRef = useRef<HTMLDivElement>(null);
  const { runningDeltas } = useAgentLiveness();
  const isAgentRunning = useCallback(
    (name: string) => runningDeltas.get(name)
      ?? agents.find(a => a.name === name)?.live.status === "running",
    [runningDeltas, agents],
  );

  const refreshData = data.refresh;
  const refresh = useCallback(() => {
    setSuggestionOverride(null);
    refreshData();
  }, [refreshData]);

  const handleResult = useCallback((r: AgentResult) => {
    setResults(prev => [r, ...prev].slice(0, 20));
    toast(r.success ? t("toast.resultSuccess", { agent: r.agent }) : t("toast.resultFailed", { error: r.error ?? t("toast.resultFailedDefault") }), r.success ? "ok" : "err");
    refresh();
  }, [refresh, toast, t]);

  const handleEvolve = async () => {
    const res = await agentOsApi.evolve();
    const evolved = (res.evolved as string[] | undefined) ?? [];
    toast(evolved.length ? t("toast.evolved", { list: evolved.join(", ") }) : t("toast.allStable"), "ok");
    refresh();
  };

  const handleSuggest = async () => {
    const res = await agentOsApi.suggest(3);
    setSuggestionOverride(res.suggestions);
    toast(t("toast.suggestionsReady", { count: res.count }), "ok");
  };

  const handleGenerate = async (desc: string) => {
    const res = await agentOsApi.generate(desc);
    if (res.status === "created") {
      toast(t("toast.agentCreated", { name: res.agent_name }), "ok");
      refresh();
    } else {
      throw new Error(res.error ?? t("toast.generateFailedDefault"));
    }
  };

  const TABS: { id: Tab; label: string }[] = [
    { id: "terminal",    label: t("tabs.terminal") },
    { id: "agents",      label: t("tabs.agents", { count: agents.length }) },
    { id: "memory",      label: t("tabs.memory", { count: records.length }) },
    { id: "evolution",   label: t("tabs.evolution") },
    { id: "performance", label: t("tabs.performance") },
    { id: "jobs",        label: t("tabs.jobs") },
  ];

  return (
    <div style={S.page}>
      {/* Header */}
      <div style={S.header}>
        <div style={S.headerTop}>
          <div style={S.title}>{t("title")}</div>
          <GoldButton variant="ghost" onClick={refresh} style={{ marginInlineStart: "auto", padding: "5px 12px", fontSize: 12 }}>
            {t("refresh")}
          </GoldButton>
        </div>
        <div style={S.tabs}>
          {TABS.map(tabDef => (
            <button key={tabDef.id} onClick={() => setTab(tabDef.id)} style={S.tab(tab === tabDef.id)}>
              {tabDef.label}
            </button>
          ))}
        </div>
      </div>

      {/* Body */}
      <div style={S.body}>
        {tab === "terminal" && (
          <>
            <div ref={terminalRef}>
              <CommandTerminal onResult={handleResult} />
            </div>
            {results.map((r, i) => (
              <ResultBox
                key={i}
                result={r}
                onRetry={() => terminalRef.current?.scrollIntoView({ behavior: "smooth", block: "start" })}
              />
            ))}
          </>
        )}
        {tab === "agents" && (data.agents.error || (data.agents.loading && !agents.length)
          ? <LoadNotice loading={data.agents.loading} error={data.agents.error} retry={refresh} />
          : <AgentGrid agents={agents} isRunning={isAgentRunning} />)}
        {tab === "memory" && (data.memory.error || (data.memory.loading && !records.length)
          ? <LoadNotice loading={data.memory.loading} error={data.memory.error} retry={refresh} />
          : <ExecutionLog records={records} />)}
        {tab === "evolution" && (
          <>
          <LoadNotice loading={data.status.loading && !status} error={data.status.error} retry={refresh} />
          <EvolutionPanel
            status={status}
            suggestions={suggestions}
            onEvolve={handleEvolve}
            onSuggest={handleSuggest}
            onGenerate={handleGenerate}
          />
          </>
        )}
        {tab === "performance" && (data.performance.error || (data.performance.loading && !perfData)
          ? <LoadNotice loading={data.performance.loading} error={data.performance.error} retry={refresh} />
          : <PerformancePanel stats={perfData} />)}
        {tab === "jobs"        && <JobsMonitor />}
      </div>
    </div>
  );
}

// ── Jobs Monitor ──────────────────────────────────────────────────────────────

export function JobsMonitor() {
  type Job = {
    job_id: string; kind: string; status: string;
    progress: number; error?: string;
    created_at: string; started_at?: string; finished_at?: string;
  };
  // Matches JobQueue.stats()'s actual shape (app/core/jobs/queue.py) — counts
  // is a nested per-status map, not a flat Record<string, number>.
  type JobStats = { total: number; active: number; dead: number; counts: Record<string, number> };
  const { t } = useTranslation("agentos");
  const toast = useToast();
  const [jobs, setJobs]       = useState<Job[]>([]);
  const [stats, setStats]     = useState<JobStats | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(false);
  const [now, setNow]         = useState(() => Date.now());

  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, []);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [jobsResult, statsResult] = await Promise.allSettled([
        apiFetch("/api/jobs"),
        apiFetch("/api/jobs/stats"),
      ]);
      if (jobsResult.status !== "fulfilled" || !jobsResult.value.ok) {
        throw new Error("Background jobs could not be loaded");
      }
      const jobsPayload = await jobsResult.value.json();
      setJobs(Array.isArray(jobsPayload.jobs) ? jobsPayload.jobs : []);

      if (statsResult.status === "fulfilled" && statsResult.value.ok) {
        try { setStats(await statsResult.value.json()); }
        catch { setStats(null); }
      } else {
        setStats(null);
      }
      setLoadError(false);
    } catch {
      setLoadError(true);
    } finally { setLoading(false); }
  }, []);

  useEffect(() => { void Promise.resolve().then(load); }, [load]);

  const cancel = async (job_id: string) => {
    try {
      const response = await apiFetch(`/api/jobs/${job_id}`, { method: "DELETE" });
      if (!response.ok) throw new Error("Job cancellation rejected");
      await load();
    } catch { toast(t("common:actions.failed"), "err"); }
  };

  const STATUS_KIND: Record<string, string> = {
    pending: "yellow", running: "blue", completed: "green", failed: "red", cancelled: "muted",
  };
  const STATUS_COLOR: Record<string, string> = {
    pending: "var(--yellow)", running: "var(--blue)", completed: "var(--green)", failed: "var(--red)", cancelled: "var(--t4)",
  };

  const elapsed = (job: Job, now: number) => {
    const start = job.started_at ? new Date(job.started_at).getTime() : new Date(job.created_at).getTime();
    const end   = job.finished_at ? new Date(job.finished_at).getTime() : now;
    const s     = Math.round((end - start) / 1000);
    return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m${s % 60}s`;
  };

  return (
    <GlassCard lift={false}>
      <div style={S.cardHeader}>
        <span>{t("jobsMonitor.title")}</span>
        <GoldButton variant="ghost" onClick={load} disabled={loading} ariaLabel={t("jobsMonitor.retry")} style={{ padding: "4px 10px", fontSize: 11 }}>
          {loading ? "…" : "↻"}
        </GoldButton>
      </div>
      {/* Stats row */}
      {stats && (
        <div style={{ display: "flex", gap: 20, marginBottom: 16, flexWrap: "wrap" as const }}>
          <StatPill label={t("jobsMonitor.stats.total")} value={stats.total} />
          <StatPill label={t("jobsMonitor.stats.active")} value={stats.active} color="var(--blue)" />
          <StatPill label={t("jobsMonitor.stats.dead")} value={stats.dead} color="var(--red)" />
          {Object.entries(stats.counts).map(([k, v]) => (
            <StatPill key={k} label={t(`jobsMonitor.status.${k}`, { defaultValue: k })} value={v} color={STATUS_COLOR[k] ?? "var(--accent)"} />
          ))}
        </div>
      )}

      {loading ? (
        <div style={{ color: "var(--t3)", fontSize: 13 }}>{t("jobsMonitor.loading")}</div>
      ) : loadError ? (
        <div role="alert" style={{ color: "var(--red)", fontSize: 13, padding: "12px 0" }}>
          {t("jobsMonitor.loadError")}
        </div>
      ) : jobs.length === 0 ? (
        <div style={{ color: "var(--t3)", fontSize: 13, textAlign: "center", padding: "20px 0" }}>
          {t("jobsMonitor.empty")}
        </div>
      ) : jobs.map(job => (
        <div key={job.job_id} style={{ padding: "10px 0", borderBottom: "1px solid var(--border)", display: "flex", gap: 12, alignItems: "center" }}>
          <div style={{ flex: 1, minWidth: 0 }}>
            <div style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 4 }}>
              <span style={{ fontSize: 12, fontWeight: 600, color: "var(--accent)" }}>{job.kind}</span>
              <span className={`badge badge-${STATUS_KIND[job.status] ?? "muted"}`}>{t(`jobsMonitor.status.${job.status}`, { defaultValue: job.status })}</span>
              <span style={{ fontSize: 10, color: "var(--t4)" }}>{elapsed(job, now)}</span>
            </div>
            {job.status === "running" && (
              <div style={{ height: 3, background: "var(--bg-base)", borderRadius: 99, overflow: "hidden" }}>
                <div style={{ height: "100%", width: `${job.progress}%`, background: STATUS_COLOR.running, borderRadius: 99, transition: "width .4s" }} />
              </div>
            )}
            {job.error && <div style={{ fontSize: 11, color: "var(--red)", marginTop: 2 }}>{job.error}</div>}
          </div>
          <span style={{ ...S.mono, fontSize: 10, color: "var(--t5)", flexShrink: 0 }}>{job.job_id.slice(0, 8)}…</span>
          {(job.status === "pending" || job.status === "running") && (
            <GoldButton variant="danger" onClick={() => cancel(job.job_id)} style={{ padding: "3px 10px", fontSize: 11 }}>
              {t("jobsMonitor.cancel")}
            </GoldButton>
          )}
        </div>
      ))}
    </GlassCard>
  );
}
