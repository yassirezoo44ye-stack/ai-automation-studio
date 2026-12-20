import { describe, expect, it } from "vitest";
import { compareStorage, parseDoctorReport } from "./doctorReport";

const fixture = (freeBlocks: number, date: string) => {
  const total = 233918464;
  const used = total - freeBlocks;
  return {
    schema: "flow.android.diagnostics.v1",
    captured_at: date, device_key: "a".repeat(64), model: "BRC-NX1", android_version: "15",
    storage: { total_bytes: total * 1024, used_bytes: used * 1024, free_bytes: freeBlocks * 1024,
      used_percent: Math.ceil(100 * used / total) },
    memory: null, battery: null, cpu_percent: null, thermal_status: null,
    apps: null, unavailable: ["memory", "battery", "cpu", "thermal", "apps"],
  };
};

describe("Android report import (local only)", () => {
  const now = () => fixture(117572000, "2026-12-20T11:58:00Z");
  const old = () => fixture(5577212, "2026-12-20T11:30:00Z");

  it("proves storage recovery from 98% to 50%", () => {
    const a = parseDoctorReport(old());
    const b = parseDoctorReport(now());
    expect(a.storage.used_percent).toBe(98);
    expect(b.storage.used_percent).toBe(50);
    expect(compareStorage(a, b)).toEqual({ freeDeltaBytes: 111994788 * 1024, usedDeltaPoints: -48 });
  });
  it("rejects corrupt capacity and percentages", () => {
    const report = now();
    expect(() => parseDoctorReport({ ...report, storage: { ...report.storage, used_percent: 0 } })).toThrow();
    expect(() => parseDoctorReport({ ...report, storage: { ...report.storage, free_bytes: -1 } })).toThrow();
  });
  it("rejects other devices and reversed or identical timestamps", () => {
    const a = parseDoctorReport(old());
    const b = parseDoctorReport(now());
    expect(compareStorage(a, { ...b, device_key: "b".repeat(64) })).toBeNull();
    expect(compareStorage(a, { ...b, storage: { ...b.storage, total_bytes: 1 } })).toBeNull();
    expect(compareStorage(b, a)).toBeNull();
    expect(compareStorage(b, b)).toBeNull();
  });
  it("keeps cached estimates separate from actual storage", () => {
    const raw = { ...now(), apps: { source: "android_diskstats_cached", inconsistent: true,
      top: [{ package: "com.dubox.drive", data_bytes: 173011000000 }] } };
    expect(parseDoctorReport(raw).apps?.inconsistent).toBe(true);
    expect(() => parseDoctorReport({ ...raw, apps: { ...raw.apps, inconsistent: false } })).toThrow();
  });
  it("rejects unsupported versions and invalid measurements", () => {
    const r = now();
    expect(() => parseDoctorReport({ ...r, schema: "wrong" })).toThrow();
    expect(() => parseDoctorReport({ ...r, battery: { percent: 101, temperature_c: 34 } })).toThrow();
    expect(() => parseDoctorReport({ ...r, cpu_percent: NaN })).toThrow();
    expect(() => parseDoctorReport({ ...r, thermal_status: 7 })).toThrow();
  });
  it("strips unrequested metadata, including nested fields", () => {
    const r = now();
    const parsed = parseDoctorReport({ ...r, serial: "private", storage: { ...r.storage, secret: "private" } });
    expect(JSON.stringify(parsed)).not.toContain("private");
  });
});
