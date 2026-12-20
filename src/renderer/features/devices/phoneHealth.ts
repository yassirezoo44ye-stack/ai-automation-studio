import { compareStorage, parseDoctorReport, type DoctorReport } from "./doctorReport";

// Local advisory thresholds, not vendor limits or a hardware-health score.
export type Finding = {
  key: "storageCritical" | "storageHigh" | "memoryPressure" | "cpuRepeated" | "cpuHigh"
    | "thermal" | "warmBattery" | "lowCharge" | "cacheMismatch" | "missing";
  severity: "review" | "priority";
};

export function parseMonitorReport(value: unknown): DoctorReport[] {
  if (!value || typeof value !== "object" || !("schema" in value)
    || value.schema !== "flow.android.monitor.v1" || !("samples" in value)
    || !Array.isArray(value.samples) || value.samples.length < 2 || value.samples.length > 10) {
    throw new Error("invalid-monitor");
  }
  const samples = value.samples.map(parseDoctorReport);
  for (let i = 0; i < samples.length; i++) {
    const sample = samples[i];
    if (sample.apps?.top.length || (i > 0 && !compareStorage(samples[i - 1], sample))) {
      throw new Error("invalid-monitor");
    }
  }
  return samples;
}

export const availableMemoryPercent = (r: DoctorReport): number | null =>
  r.memory ? 100 * r.memory.available_bytes / r.memory.total_bytes : null;

export function assessHealth(samples: readonly DoctorReport[]): Finding[] {
  const findings: Finding[] = [];
  const add = (key: Finding["key"], severity: Finding["severity"] = "review") =>
    findings.push({ key, severity });
  const any = (predicate: (r: DoctorReport) => boolean) => samples.some(predicate);
  if (any(r => r.storage.used_percent >= 90)) add("storageCritical", "priority");
  else if (any(r => r.storage.used_percent >= 80)) add("storageHigh");
  if (any(r => { const p = availableMemoryPercent(r); return p !== null && p <= 15; })) add("memoryPressure");
  const highCpu = (r: DoctorReport) => r.cpu_percent !== null && r.cpu_percent >= 80;
  if (samples.some((r, i) => i > 0 && highCpu(samples[i - 1]) && highCpu(r))) add("cpuRepeated");
  else if (any(highCpu)) add("cpuHigh");
  if (any(r => r.thermal_status !== null && r.thermal_status > 0)) add("thermal", "priority");
  if (any(r => r.battery?.temperature_c != null && r.battery.temperature_c >= 40)) add("warmBattery");
  if (any(r => r.battery?.percent != null && r.battery.percent <= 15)) add("lowCharge");
  if (any(r => r.apps?.inconsistent === true)) add("cacheMismatch");
  if (any(r => r.unavailable.length > 0 || r.memory === null || r.battery?.percent == null
    || r.battery.temperature_c == null || r.cpu_percent === null || r.thermal_status === null || r.apps === null)) add("missing");
  return findings;
}

export function compareHealth(before: DoctorReport, after: DoctorReport) {
  const storage = compareStorage(before, after);
  if (!storage) return null;
  const delta = (a: number | null | undefined, b: number | null | undefined) =>
    a == null || b == null ? null : b - a;
  return {
    ...storage,
    memoryDeltaBytes: before.memory && after.memory && before.memory.total_bytes === after.memory.total_bytes
      ? after.memory.available_bytes - before.memory.available_bytes : null,
    cpuDeltaPoints: delta(before.cpu_percent, after.cpu_percent),
    batteryDeltaPoints: delta(before.battery?.percent, after.battery?.percent),
    temperatureDeltaC: delta(before.battery?.temperature_c, after.battery?.temperature_c),
  };
}
