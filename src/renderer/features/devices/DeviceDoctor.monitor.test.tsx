import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { peekAssistantHandoff } from "../../shared/utils/assistantHandoff";
import { DeviceDoctor } from "./DeviceDoctor";

const { navigate } = vi.hoisted(() => ({ navigate: vi.fn() }));
vi.mock("../../contexts/app", () => ({ useAppContext: () => ({ setPage: navigate }) }));
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (key: string) => key, i18n: { language: "en" } }) }));

const sample = (second: string, cpu: number) => ({
  schema: "flow.android.diagnostics.v1", captured_at: `2026-12-20T12:00:${second}Z`,
  device_key: "a".repeat(64), model: "Private model", android_version: "15",
  storage: { total_bytes: 100, used_bytes: 50, free_bytes: 50, used_percent: 50 },
  memory: { total_bytes: 100, available_bytes: 42 },
  battery: { percent: 74, temperature_c: 30.2 }, cpu_percent: cpu, thermal_status: 0,
  apps: { source: "android_diskstats_cached", inconsistent: true, top: [] }, unavailable: [],
});
const report = { schema: "flow.android.monitor.v1", samples: [sample("00", 85), sample("15", 90)] };
function choose(value: unknown) {
  const json = JSON.stringify(value);
  fireEvent.change(screen.getByLabelText("doctor.current"), {
    target: { files: [{ size: json.length, text: async () => json }] },
  });
}
function openDoctor() {
  const result = render(<DeviceDoctor />);
  const details = result.container.querySelector("details");
  if (details) details.open = true;
}

describe("Device Doctor monitoring import", () => {
  beforeEach(() => { sessionStorage.clear(); navigate.mockClear(); });
  afterEach(cleanup);

  it("imports monitor measurements, shows flags, and only drafts history on explicit click", async () => {
    openDoctor();
    choose(report);
    await waitFor(() => expect(screen.getByText("health.findings.cpuRepeated")).toBeTruthy());
    expect(screen.getByText("health.findings.cacheMismatch")).toBeTruthy();
    expect(screen.getByText("health.samples")).toBeTruthy();
    expect(screen.getByText("doctor.delta")).toBeTruthy();
    expect(peekAssistantHandoff()).toBe("");
    expect(navigate).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "phoneSkills.analyzeReport" }));
    const draft = peekAssistantHandoff();
    expect(draft.match(/captured_at:/g)).toHaveLength(2);
    expect(draft).not.toContain("Private model");
    expect(draft).not.toContain("a".repeat(64));
    expect(navigate).toHaveBeenCalledWith("ai");
  });
  it("rejects mixed-device sessions and clears old samples", async () => {
    openDoctor();
    choose(report);
    await waitFor(() => expect(screen.getByText("health.samples")).toBeTruthy());
    choose({ ...report, samples: [report.samples[0], { ...report.samples[1], device_key: "b".repeat(64) }] });
    await waitFor(() => expect(screen.getByText("doctor.invalid")).toBeTruthy());
    expect(screen.queryByText("health.samples")).toBeNull();
    expect(navigate).not.toHaveBeenCalled();
  });
});
