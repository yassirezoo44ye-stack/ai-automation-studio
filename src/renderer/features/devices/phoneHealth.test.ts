import { describe, expect, it } from "vitest";
import type { DoctorReport } from "./doctorReport";
import { assessHealth, availableMemoryPercent, compareHealth, parseMonitorReport } from "./phoneHealth";
import { diagnosticPrompt } from "./phoneSkillPrompts";

const sample = (second = 0, changes: Partial<DoctorReport> = {}): DoctorReport => ({
  schema: "flow.android.diagnostics.v1",
  captured_at: `2026-12-20T12:00:${String(second).padStart(2, "0")}Z`,
  device_key: "a".repeat(64), model: "Private model", android_version: "15",
  storage: { total_bytes: 240000000000, used_bytes: 120000000000, free_bytes: 120000000000, used_percent: 50 },
  memory: { total_bytes: 12000000000, available_bytes: 5100000000 },
  battery: { percent: 74, temperature_c: 30.2 }, cpu_percent: 21, thermal_status: 0,
  apps: { source: "android_diskstats_cached", inconsistent: true, top: [] }, unavailable: [],
  ...changes,
});
const monitor = (samples: DoctorReport[]) => ({ schema: "flow.android.monitor.v1", samples });
const keys = (samples: DoctorReport[]) => assessHealth(samples).map(f => f.key);

describe("local preventive phone review", () => {
  it("flags the supplied pattern of stale cache without inventing other faults", () => {
    expect(keys([sample()])).toEqual(["cacheMismatch"]);
    expect(availableMemoryPercent(sample())).toBe(42.5);
  });
  it("uses advisory thresholds and distinguishes a single CPU spike from repeated high samples", () => {
    const high = sample(0, { cpu_percent: 80 });
    expect(keys([high, sample(15)])).toContain("cpuHigh");
    expect(keys([high, sample(15, { cpu_percent: 95 })])).toContain("cpuRepeated");
    expect(keys([high, sample(15, { cpu_percent: null }), sample(30, { cpu_percent: 90 })])).not.toContain("cpuRepeated");
  });
  it("detects storage pressure, low available RAM, charge and thermal observations", () => {
    const r = sample(0, {
      storage: { total_bytes: 100, used_bytes: 90, free_bytes: 10, used_percent: 90 },
      memory: { total_bytes: 100, available_bytes: 15 },
      battery: { percent: 15, temperature_c: 40 }, thermal_status: 1,
    });
    expect(keys([r])).toEqual(["storageCritical", "memoryPressure", "thermal", "warmBattery", "lowCharge", "cacheMismatch"]);
    expect(keys([sample(0, { storage: { total_bytes: 100, used_bytes: 80, free_bytes: 20, used_percent: 80 } })])).toContain("storageHigh");
  });
  it("does not treat unavailable readings as zero or infer safety", () => {
    const r = sample(0, { memory: null, battery: null, cpu_percent: null, thermal_status: null, apps: null });
    expect(availableMemoryPercent(r)).toBeNull();
    expect(keys([r])).toEqual(["missing"]);
  });
  it("validates finite ordered same-device monitor sessions and strips unknown metadata", () => {
    const a = sample(), b = sample(15);
    const parsed = parseMonitorReport(monitor([{ ...a, secret: "unsolicited" } as DoctorReport, b]));
    expect(parsed).toEqual([a, b]);
    expect(() => parseMonitorReport(monitor([a]))).toThrow();
    expect(() => parseMonitorReport(monitor(Array.from({ length: 11 }, (_, i) => sample(i))))).toThrow();
    expect(() => parseMonitorReport(monitor([b, a]))).toThrow();
    expect(() => parseMonitorReport(monitor([a, sample(15, { device_key: "b".repeat(64) })]))).toThrow();
    expect(() => parseMonitorReport(monitor([a, sample(15, { apps: { source: "android_diskstats_cached", inconsistent: true,
      top: [{ package: "com.private", data_bytes: 1 }] } })]))).toThrow();
  });
  it("compares real deltas, refusing invalid baseline and keeping missing values null", () => {
    const first = sample(), last = sample(15, { cpu_percent: 50, battery: { percent: 75, temperature_c: 32 }, memory: null });
    expect(compareHealth(first, last)).toEqual({ freeDeltaBytes: 0, usedDeltaPoints: 0,
      memoryDeltaBytes: null, cpuDeltaPoints: 29, batteryDeltaPoints: 1, temperatureDeltaC: 1.8000000000000007 });
    expect(compareHealth(last, first)).toBeNull();
  });
  it("prepares the measurement history without disclosing device identity or package IDs", () => {
    const earlier = sample(0, { apps: { source: "android_diskstats_cached", inconsistent: true,
      top: [{ package: "com.private.app", data_bytes: 1 }] } });
    const draft = diagnosticPrompt(sample(15), "ar", [earlier]);
    expect(draft.match(/captured_at:/g)).toHaveLength(2);
    expect(draft).toContain("2026-12-20T12:00:00.000Z");
    expect(draft).toContain("2026-12-20T12:00:15.000Z");
    expect(draft).not.toContain("Private model");
    expect(draft).not.toContain(earlier.device_key);
    expect(draft).not.toContain("com.private.app");
  });
});
