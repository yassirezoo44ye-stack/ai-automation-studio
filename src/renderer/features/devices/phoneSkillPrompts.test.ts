import { describe, expect, it } from "vitest";
import { diagnosticPrompt, PHONE_AI_SKILLS } from "./phoneSkillPrompts";
import type { DoctorReport } from "./doctorReport";

const report: DoctorReport = {
  schema: "flow.android.diagnostics.v1", captured_at: "2026-12-20T11:58:00Z",
  model: "Private model", android_version: "15", device_key: "a".repeat(64),
  storage: { total_bytes: 200 * 1024 ** 3, used_bytes: 100 * 1024 ** 3, free_bytes: 100 * 1024 ** 3, used_percent: 50 },
  memory: null, battery: { percent: 45, temperature_c: 29 }, cpu_percent: null,
  thermal_status: 0, apps: { source: "android_diskstats_cached", inconsistent: true, top: [{ package: "com.private.app", data_bytes: 1 }] },
  unavailable: ["memory", "cpu"],
};

describe("Phone AI prompt privacy", () => {
  it("only copies numeric measurements and capture time; excludes raw package and identifying data", () => {
    const draft = diagnosticPrompt(report, "en");
    expect(draft).toContain("50% used");
    expect(draft).toContain("100.00 GiB free");
    expect(draft).toContain("battery charge (%): 45");
    expect(draft).toContain("thermal status (0–6): 0");
    expect(draft).toContain("cached app sizes inconsistent: true");
    expect(draft).not.toContain(report.device_key);
    expect(draft).not.toContain(report.model);
    expect(draft).not.toContain("com.private.app");
  });
  it("labels missing measurements and never asks the assistant to claim execution", () => {
    const draft = diagnosticPrompt(report, "en");
    expect(draft).toContain("recent CPU (%): unavailable");
    expect(draft).toContain("Do not claim live phone access");
    expect(draft).toContain("or execute any action");
  });
  it("creates an Arabic request and exposes six explicit skills", () => {
    expect(diagnosticPrompt(report, "ar-AE")).toContain("لا تنفّذ أي إجراء");
    expect(new Set(PHONE_AI_SKILLS).size).toBe(6);
    expect(PHONE_AI_SKILLS).toContain("network");
  });
});

