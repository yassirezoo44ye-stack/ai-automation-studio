import { useRef, useState, type ChangeEvent } from "react";
import { useTranslation } from "react-i18next";
import { useAppContext } from "../../contexts/app";
import { handOffToAssistant, peekAssistantHandoff } from "../../shared/utils/assistantHandoff";
import { diagnosticPrompt } from "./phoneSkillPrompts";
import { compareStorage, parseDoctorReport, type DoctorReport } from "./doctorReport";
import { parseMonitorReport } from "./phoneHealth";
import { PhoneHealthReview } from "./PhoneHealthReview";

const card = { background: "var(--bg-elevated)", border: "1px solid var(--b1)", borderRadius: 12, padding: 16 };
const uploadStyle = { maxWidth: "100%", color: "var(--t2)", marginTop: 6 };
const GiB = (bytes: number) => (bytes / 1024 ** 3).toFixed(2);
const MAX_REPORT_BYTES = 128 * 1024;

// Files are explicitly chosen by the user and processed only in this component.
export function DeviceDoctor() {
  const { t, i18n } = useTranslation("devices");
  const { setPage } = useAppContext();
  const [handoffError, setHandoffError] = useState(false);
  const [current, setCurrent] = useState<DoctorReport | null>(null);
  const [before, setBefore] = useState<DoctorReport | null>(null);
  const [history, setHistory] = useState<DoctorReport[]>([]);
  const [errors, setErrors] = useState<{ current?: string; before?: string }>({});
  const [pending, setPending] = useState<{ current?: boolean; before?: boolean }>({});
  const generations = useRef({ current: 0, before: 0 });
  const currentInput = useRef<HTMLInputElement>(null);
  const beforeInput = useRef<HTMLInputElement>(null);
  const baseline = before ?? (history.length > 1 ? history[0] : null);
  const comparison = current && baseline ? compareStorage(baseline, current) : null;

  const clear = () => {
    generations.current.current++;
    generations.current.before++;
    setCurrent(null);
    setBefore(null);
    setHistory([]);
    setErrors({});
    setHandoffError(false);
    setPending({});
    if (currentInput.current) currentInput.current.value = "";
    if (beforeInput.current) beforeInput.current.value = "";
  };

  async function importFile(event: ChangeEvent<HTMLInputElement>, target: "current" | "before") {
    const file = event.target.files?.[0];
    const generation = ++generations.current[target];
    const save = target === "current" ? setCurrent : setBefore;
    save(null);
    if (target === "current") setHistory([]);
    setErrors(prev => ({ ...prev, [target]: undefined }));
    setPending(prev => ({ ...prev, [target]: !!file }));
    if (!file) return;
    try {
      if (file.size > MAX_REPORT_BYTES) throw new Error("oversized");
      const raw: unknown = JSON.parse(await file.text());
      if (target === "current" && raw && typeof raw === "object" && "schema" in raw && raw.schema === "flow.android.monitor.v1") {
        const reports = parseMonitorReport(raw);
        if (generation === generations.current[target]) {
          setHistory(reports);
          save(reports[reports.length - 1]);
        }
      } else {
        const report = parseDoctorReport(raw);
        if (generation === generations.current[target]) save(report);
      }
    } catch {
      if (generation === generations.current[target]) setErrors(prev => ({ ...prev, [target]: "doctor.invalid" }));
    } finally {
      if (generation === generations.current[target]) setPending(prev => ({ ...prev, [target]: false }));
    }
  }

  function prepareAnalysis() {
    if (!current) return;
    const previous = history.length > 1 ? history.slice(0, -1) : comparison && baseline ? [baseline] : [];
    const prompt = diagnosticPrompt(current, i18n.language, previous);
    handOffToAssistant(prompt);
    if (peekAssistantHandoff() !== prompt) { setHandoffError(true); return; }
    setPage("ai");
  }

  const unknown = t("doctor.unknown");
  const date = (stamp: string) => new Date(stamp).toLocaleString(i18n.language);
  const storageColor = current && current.storage.used_percent >= 90 ? "#e74c3c" : "var(--accent)";

  return (
    <details style={{ ...card, marginBottom: 20 }}>
      <summary style={{ color: "var(--t1)", fontWeight: 700, cursor: "pointer" }}>{t("doctor.title")}</summary>
      <div style={{ marginTop: 12, display: "grid", gap: 14, color: "var(--t2)" }}>
        <p style={{ margin: 0, fontSize: 13 }}>{t("doctor.privacy")}</p>
        <a href={`${import.meta.env.BASE_URL}device-doctor.py`} download="device-doctor.py" style={{ color: "var(--accent)", width: "fit-content" }}>
          {t("doctor.download")}
        </a>
        <p style={{ margin: 0, fontSize: 13 }}>{t("doctor.instructions")}</p>
        <code dir="ltr" style={{ display: "block", overflowX: "auto", background: "var(--bg-input)", padding: 10 }}>
          python device-doctor.py --output flow-device-report.json
        </code>
        <details>
          <summary style={{ cursor: "pointer" }}>{t("health.monitor")}</summary>
          <p style={{ fontSize: 13 }}>{t("health.monitorInstructions")}</p>
          <code dir="ltr" style={{ display: "block", overflowX: "auto", background: "var(--bg-input)", padding: 10 }}>
            python device-doctor.py --samples 3 --interval 15 --output flow-device-monitor.json
          </code>
        </details>
        <div style={{ display: "grid", gap: 10, gridTemplateColumns: "repeat(auto-fit, minmax(min(240px, 100%), 1fr))" }}>
          {(["current", "before"] as const).map(target => (
            <div key={target} style={{ minWidth: 0 }}>
              <label style={{ display: "block", fontSize: 13 }}>
                {t(`doctor.${target}`)}
                <input ref={target === "current" ? currentInput : beforeInput} type="file" accept=".json,application/json"
                  style={{ ...uploadStyle, display: "block" }} onChange={event => { void importFile(event, target); }} />
              </label>
              {pending[target] && <p role="status">{t("doctor.reading")}</p>}
              {errors[target] && <p role="alert" style={{ color: "#e74c3c" }}>{t(errors[target])}</p>}
            </div>
          ))}
        </div>
        {(current || before || errors.current || errors.before || pending.current || pending.before) &&
          <button type="button" onClick={clear} style={{ width: "fit-content", padding: "8px 14px", background: "var(--bg-input)",
            border: "1px solid var(--b1)", borderRadius: 8, color: "var(--t2)", cursor: "pointer" }}>{t("doctor.clear")}</button>}
        {before && <p style={{ margin: 0, fontSize: 12 }}>{t("doctor.baseline", { model: before.model, date: date(before.captured_at) })}</p>}
        {current && (
          <section aria-label={t("doctor.results")} style={{ display: "grid", gap: 12 }}>
            <div>
              <h3 style={{ margin: 0, color: "var(--t1)", overflowWrap: "anywhere" }}>{current.model} · Android {current.android_version}</h3>
              <p style={{ margin: "4px 0", fontSize: 12 }}>{t("doctor.captured", { date: date(current.captured_at) })}</p>
            </div>
            <button type="button" onClick={prepareAnalysis} style={{ width: "fit-content", padding: "9px 12px", borderRadius: 8, background: "var(--bg-input)", border: "1px solid var(--b1)", color: "var(--t1)", cursor: "pointer" }}>{t("phoneSkills.analyzeReport")}</button>
            <p style={{ margin: 0, fontSize: 12 }}>{t("phoneSkills.analysisPrivacy")}</p>
            {handoffError && <p role="alert">{t("phoneSkills.handoffError")}</p>}
            <div style={card}>
              <strong>{t("doctor.storage")} · {current.storage.used_percent}%</strong>
              <div role="progressbar" aria-label={t("doctor.storage")} aria-valuemin={0} aria-valuemax={100}
                aria-valuenow={current.storage.used_percent} style={{ height: 8, background: "var(--b1)", borderRadius: 6, margin: "10px 0", overflow: "hidden" }}>
                <div style={{ height: "100%", width: `${current.storage.used_percent}%`, background: storageColor }} />
              </div>
              <div>{t("doctor.capacity", { used: GiB(current.storage.used_bytes), free: GiB(current.storage.free_bytes), total: GiB(current.storage.total_bytes) })}</div>
              {current.storage.used_percent >= 90 && <p role="status">{t("doctor.storageWarning")}</p>}
            </div>
            {baseline && (comparison ? (
              <div style={card}>
                <strong>{t("doctor.comparison")}</strong>
                <p>{t("doctor.delta", { before: baseline.storage.used_percent, after: current.storage.used_percent,
                  delta: (comparison.freeDeltaBytes >= 0 ? "+" : "") + GiB(comparison.freeDeltaBytes) })}</p>
              </div>
            ) : <p role="alert">{t("doctor.incomparable")}</p>)}
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(min(190px, 100%), 1fr))", gap: 10 }}>
              <div style={card}><strong>{t("doctor.ram")}</strong><p>{current.memory ? t("doctor.ramValue", { available: GiB(current.memory.available_bytes), total: GiB(current.memory.total_bytes) }) : unknown}</p></div>
              <div style={card}><strong>{t("doctor.battery")}</strong><p>{current.battery?.percent != null ? `${current.battery.percent}%` : unknown} · {current.battery?.temperature_c != null ? `${current.battery.temperature_c}°C` : unknown}</p></div>
              <div style={card}><strong>{t("doctor.cpu")}</strong><p>{current.cpu_percent != null ? `${current.cpu_percent}%` : unknown}</p></div>
              <div style={card}><strong>{t("doctor.thermal")}</strong><p>{current.thermal_status != null ? `${current.thermal_status}/6` : unknown}</p></div>
            </div>
            <PhoneHealthReview samples={history.length ? history : [current]} baseline={before} />
            {current.unavailable.length > 0 && <p role="status" style={{ margin: 0 }}>{t("doctor.partial")}</p>}
            {current.apps && (
              <div style={card}>
                <strong>{t("doctor.apps")}</strong>
                <p style={{ fontSize: 13 }}>{t("doctor.cached")}</p>
                {current.apps.inconsistent && <p role="alert" style={{ color: "#e74c3c" }}>{t("doctor.inconsistent")}</p>}
                {history.length > 1 ? <p>{t("health.noPackageList")}</p> : <ol style={{ paddingInlineStart: 22, marginBottom: 0 }}>
                  {current.apps.top.map(item => <li key={item.package} style={{ overflowWrap: "anywhere", paddingBlock: 5 }}><bdi>{item.package}</bdi> — {GiB(item.data_bytes)} GiB</li>)}
                </ol>}
              </div>
            )}
          </section>
        )}
      </div>
    </details>
  );
}

