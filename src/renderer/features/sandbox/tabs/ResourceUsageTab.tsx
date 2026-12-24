/**
 * ResourceUsageTab — peak CPU/memory columns for one worker. Deliberately
 * plain numbers, no charting library or time-series — the phase explicitly
 * excludes an OpenTelemetry-style metrics pipeline; sandbox_workers only
 * stores peak values, matching usage_records' counter style elsewhere in
 * this codebase.
 * Data: GET /sandbox/workers/{id}/resource-usage
 */
import { useState, useEffect } from "react";
import { useTranslation } from "react-i18next";
import { apiFetch, parseJSON } from "../../../shared/utils/api";
import { GlassCard } from "../../../shared/ui/gold";
import { ErrorState } from "../../../shared/ui/StateViews";

interface ResourceUsage {
  worker_id: string;
  backend: string;
  status: string;
  cpu_seconds_used: number | null;
  memory_mb_peak: number | null;
}

export function ResourceUsageTab({ workerId }: { workerId: string }) {
  const { t } = useTranslation("sandbox");
  const [usage, setUsage] = useState<ResourceUsage | null>(null);
  const [loadError, setLoadError] = useState(false);
  const [attempt, setAttempt] = useState(0);

  // Reset while switching workers — render-time state adjustment.
  const [prevWorkerId, setPrevWorkerId] = useState(workerId);
  if (prevWorkerId !== workerId) { setPrevWorkerId(workerId); setUsage(null); setLoadError(false); }

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const r = await apiFetch(`/sandbox/workers/${workerId}/resource-usage`);
        if (!r.ok) throw new Error();
        const d = await parseJSON<ResourceUsage>(r, "resource usage");
        if (alive) setUsage(d);
      } catch { if (alive) setLoadError(true); }
    })();
    return () => { alive = false; };
  }, [workerId, attempt]);

  if (loadError) {
    return <ErrorState compact message={t("resourceUsage.loadFailed")} onRetry={() => { setLoadError(false); setAttempt(n => n + 1); }} />;
  }

  if (usage === null) {
    return <div style={{ fontSize: 12, color: "var(--t4)" }}>{t("resourceUsage.loading")}</div>;
  }

  const cells: [string, string][] = [
    [t("resourceUsage.backend"), usage.backend],
    [t("resourceUsage.status"), t(`status.${usage.status}`, { defaultValue: usage.status })],
    [t("resourceUsage.cpuSeconds"), usage.cpu_seconds_used != null ? usage.cpu_seconds_used.toFixed(2) : "—"],
    [t("resourceUsage.peakMemory"), usage.memory_mb_peak != null ? usage.memory_mb_peak.toFixed(1) : "—"],
  ];

  return (
    <div style={{ display: "grid", gridTemplateColumns: "repeat(2, 1fr)", gap: 12 }}>
      {cells.map(([label, value]) => (
        <GlassCard key={label} lift={false} style={{ padding: "10px 14px" }}>
          <div style={{ fontSize: 10, color: "var(--t5)", textTransform: "uppercase", fontWeight: 700, marginBottom: 4 }}>{label}</div>
          <div style={{ fontSize: 14, color: "var(--t2)", fontWeight: 600 }}>{value}</div>
        </GlassCard>
      ))}
    </div>
  );
}
