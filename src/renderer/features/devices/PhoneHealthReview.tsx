import { useTranslation } from "react-i18next";
import type { DoctorReport } from "./doctorReport";
import { assessHealth, availableMemoryPercent, compareHealth } from "./phoneHealth";

const panel = { border: "1px solid var(--b1)", borderRadius: 10, padding: 12 };
const number = (n: number | null | undefined, unit: string, unknown: string) =>
  n == null ? unknown : `${n.toFixed(1)}${unit}`;
const delta = (n: number | null, unit: string, unknown: string) =>
  n == null ? unknown : `${n > 0 ? "+" : ""}${n.toFixed(1)}${unit}`;

export function PhoneHealthReview({ samples, baseline }: {
  samples: readonly DoctorReport[];
  baseline: DoctorReport | null;
}) {
  const { t, i18n } = useTranslation("devices");
  const findings = assessHealth(samples);
  const unknown = t("doctor.unknown");
  const last = samples[samples.length - 1];
  if (!last) return null;
  const earlier = baseline ?? (samples.length > 1 ? samples[0] : null);
  const comparison = earlier ? compareHealth(earlier, last) : null;
  return (
    <section aria-label={t("health.title")} style={{ ...panel, display: "grid", gap: 10 }}>
      <strong style={{ color: "var(--t1)" }}>{t("health.title")}</strong>
      <p style={{ margin: 0, fontSize: 12 }}>{t("health.thresholds")}</p>
      {findings.length ? <ul style={{ margin: 0, paddingInlineStart: 22 }}>
        {findings.map(f => <li key={f.key} style={{ marginBlock: 6 }}>
          <strong>{t(`health.${f.severity}`)}: </strong>{t(`health.findings.${f.key}`)}
        </li>)}
      </ul> : <p role="status" style={{ margin: 0 }}>{t("health.noFlags")}</p>}
      {comparison && <div style={panel}>
        <strong>{t("health.change")}</strong>
        <p style={{ marginBlock: 6 }}>{t("health.changeValues", {
          memory: delta(comparison.memoryDeltaBytes == null ? null : comparison.memoryDeltaBytes / 1024 ** 3, " GiB", unknown),
          cpu: delta(comparison.cpuDeltaPoints, " pp", unknown),
          battery: delta(comparison.batteryDeltaPoints, " pp", unknown),
          temperature: delta(comparison.temperatureDeltaC, " °C", unknown),
        })}</p>
        <small>{t("health.changeCaveat")}</small>
      </div>}
      {samples.length > 1 && <details>
        <summary style={{ cursor: "pointer" }}>{t("health.samples", { count: samples.length })}</summary>
        <div style={{ overflowX: "auto", marginTop: 8 }}>
          <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 12 }}>
            <thead><tr>
              {["time", "storage", "memory", "cpu", "battery", "temperature", "thermal"].map(key =>
                <th key={key} scope="col" style={{ padding: 7, textAlign: "start" }}>{t(`health.columns.${key}`)}</th>)}
            </tr></thead>
            <tbody>{samples.map(r => <tr key={r.captured_at} style={{ borderTop: "1px solid var(--b1)" }}>
              <td style={{ padding: 7 }}>{new Date(r.captured_at).toLocaleString(i18n.language)}</td>
              {[number(r.storage.used_percent, "%", unknown), number(availableMemoryPercent(r), "%", unknown),
                number(r.cpu_percent, "%", unknown), number(r.battery?.percent, "%", unknown),
                number(r.battery?.temperature_c, "°C", unknown),
                r.thermal_status == null ? unknown : `${r.thermal_status}/6`].map((value, i) =>
                <td key={i} style={{ padding: 7 }}>{value}</td>)}
            </tr>)}</tbody>
          </table>
        </div>
      </details>}
    </section>
  );
}
