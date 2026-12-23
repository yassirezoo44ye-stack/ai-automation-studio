// Local, untrusted file import. No HTTP requests or arbitrary shell execution.
export interface DoctorReport {
  schema: "flow.android.diagnostics.v1";
  captured_at: string;
  device_key: string;
  model: string;
  android_version: string;
  storage: { total_bytes: number; used_bytes: number; free_bytes: number; used_percent: number };
  memory: { total_bytes: number; available_bytes: number } | null;
  battery: { percent: number | null; temperature_c: number | null } | null;
  cpu_percent: number | null;
  thermal_status: number | null;
  apps: { source: "android_diskstats_cached"; inconsistent: boolean; top: { package: string; data_bytes: number }[] } | null;
  unavailable: string[];
}

const isObject = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);
const num = (v: unknown, min: number, max: number): v is number =>
  typeof v === "number" && Number.isFinite(v) && v >= min && v <= max;
const bytes = (v: unknown): v is number => num(v, 0, Number.MAX_SAFE_INTEGER) && Number.isSafeInteger(v);
const shortString = (v: unknown, max: number): v is string => typeof v === "string" && v.length > 0 && v.length <= max;
const nullableNum = (v: unknown, min: number, max: number) => v === null || num(v, min, max);
const missingKeys = new Set(["memory", "battery", "cpu", "thermal", "apps"]);

export function parseDoctorReport(value: unknown): DoctorReport {
  if (!isObject(value) || value.schema !== "flow.android.diagnostics.v1"
    || !shortString(value.device_key, 64) || !/^[a-f0-9]{64}$/.test(value.device_key)
    || !shortString(value.captured_at, 40) || !/^\d{4}-\d{2}-\d{2}T/.test(value.captured_at)
    || !Number.isFinite(Date.parse(value.captured_at))
    || !shortString(value.model, 120) || !shortString(value.android_version, 40)) throw new Error("invalid-report");

  const s = value.storage;
  if (!isObject(s) || !bytes(s.total_bytes) || s.total_bytes === 0 || !bytes(s.used_bytes)
    || !bytes(s.free_bytes) || s.used_bytes > s.total_bytes - s.free_bytes
    || !num(s.used_percent, 0, 100) || !Number.isInteger(s.used_percent)) throw new Error("invalid-storage");
  // df computes the percentage using used + available, excluding reserved blocks.
  const usable = s.used_bytes + s.free_bytes;
  if (usable === 0 || Math.abs(100 * s.used_bytes / usable - s.used_percent) > 1) throw new Error("invalid-storage");

  const m = value.memory;
  if (m !== null && (!isObject(m) || !bytes(m.total_bytes) || m.total_bytes === 0 ||
    !bytes(m.available_bytes) || m.available_bytes > m.total_bytes)) throw new Error("invalid-memory");
  const b = value.battery;
  if (b !== null && (!isObject(b) || !nullableNum(b.percent, 0, 100) ||
    !nullableNum(b.temperature_c, -50, 150))) throw new Error("invalid-battery");
  if (!nullableNum(value.cpu_percent, 0, 100) || !nullableNum(value.thermal_status, 0, 6)
    || (value.thermal_status !== null && !Number.isInteger(value.thermal_status))) throw new Error("invalid-performance");

  const a = value.apps;
  if (a !== null) {
    if (!isObject(a) || a.source !== "android_diskstats_cached" || typeof a.inconsistent !== "boolean"
      || !Array.isArray(a.top) || a.top.length > 20) throw new Error("invalid-apps");
    const seen = new Set<string>();
    let last = Number.MAX_SAFE_INTEGER;
    let exceedsLive = 0;
    for (const item of a.top) {
      if (!isObject(item) || !shortString(item.package, 200) || !/^[A-Za-z0-9._]+$/.test(item.package)
        || seen.has(item.package) || !bytes(item.data_bytes) || item.data_bytes > last) throw new Error("invalid-apps");
      seen.add(item.package);
      last = item.data_bytes;
      exceedsLive += item.data_bytes;
    }
    if (exceedsLive > s.used_bytes && !a.inconsistent) throw new Error("invalid-apps");
  }
  if (!Array.isArray(value.unavailable) || value.unavailable.length > missingKeys.size
    || value.unavailable.some(v => typeof v !== "string" || !missingKeys.has(v))
    || new Set(value.unavailable).size !== value.unavailable.length) throw new Error("invalid-unavailable");
  // Drop unknown report fields; don't retain raw text or any unsolicited metadata.
  const report = value as unknown as DoctorReport;
  return {
    schema: report.schema, captured_at: report.captured_at, device_key: report.device_key,
    model: report.model, android_version: report.android_version,
    storage: { total_bytes: s.total_bytes, used_bytes: s.used_bytes, free_bytes: s.free_bytes, used_percent: s.used_percent },
    memory: report.memory && { total_bytes: report.memory.total_bytes, available_bytes: report.memory.available_bytes },
    battery: report.battery && { percent: report.battery.percent, temperature_c: report.battery.temperature_c },
    cpu_percent: report.cpu_percent, thermal_status: report.thermal_status,
    apps: report.apps && { source: report.apps.source, inconsistent: report.apps.inconsistent,
      top: report.apps.top.map(item => ({ package: item.package, data_bytes: item.data_bytes })) },
    unavailable: [...report.unavailable],
  };
}

export function compareStorage(before: DoctorReport, after: DoctorReport) {
  if (before.device_key !== after.device_key || before.storage.total_bytes !== after.storage.total_bytes
    || Date.parse(before.captured_at) >= Date.parse(after.captured_at)) return null;
  return { freeDeltaBytes: after.storage.free_bytes - before.storage.free_bytes,
    usedDeltaPoints: after.storage.used_percent - before.storage.used_percent };
}
