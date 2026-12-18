import { describe, it, expect, vi, beforeEach } from "vitest";
import { apiFetch } from "../../../utils/api";
import { runTemplate, TEMPLATE_STEPS, templateDefinitionName } from "../workflowTemplates";

vi.mock("../../../utils/api", () => ({ apiFetch: vi.fn() }));
const fetchMock = vi.mocked(apiFetch);
const json = (status: number, body: unknown) =>
  ({ ok: status >= 200 && status < 300, status, json: async () => body }) as unknown as Response;

describe("workflow templates", () => {
  beforeEach(() => fetchMock.mockReset());

  it("every runnable template has steps, so no run can be step-less", () => {
    for (const steps of Object.values(TEMPLATE_STEPS)) {
      expect(steps.length).toBeGreaterThan(0);
      for (const s of steps) expect(s.kind).toBe("noop");
    }
    expect(TEMPLATE_STEPS.approval.some(s => s.requires_approval)).toBe(true);
  });

  it("saves the definition when missing, then starts a run with its id", async () => {
    fetchMock
      .mockResolvedValueOnce(json(200, { items: [] }))
      .mockResolvedValueOnce(json(201, { id: "def-1", name: templateDefinitionName("sequential") }))
      .mockResolvedValueOnce(json(202, { run_id: "run-1", status: "pending" }));
    await expect(runTemplate("sequential", "org-1")).resolves.toBe("run-1");
    const [defPath, defInit] = fetchMock.mock.calls[1];
    expect(defPath).toBe("/api/automations");
    expect(defInit?.method).toBe("POST");
    expect(JSON.parse(String(defInit?.body)).definition.steps).toHaveLength(3);
    const [runPath, runInit] = fetchMock.mock.calls[2];
    expect(runPath).toBe("/api/automation-runs");
    expect(JSON.parse(String(runInit?.body)).definition_id).toBe("def-1");
  });

  it("reuses the organization's saved definition without trying to create it", async () => {
    fetchMock
      .mockResolvedValueOnce(json(200, { items: [{ id: "other", name: "x" }, { id: "def-9", name: templateDefinitionName("parallel") }] }))
      .mockResolvedValueOnce(json(202, { run_id: "run-9" }));
    await expect(runTemplate("parallel", "org-1")).resolves.toBe("run-9");
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(JSON.parse(String(fetchMock.mock.calls[1][1]?.body)).definition_id).toBe("def-9");
  });

  it("does not start a run when the definition can't be saved", async () => {
    fetchMock.mockResolvedValueOnce(json(200, { items: [] })).mockResolvedValueOnce(json(500, {}));
    await expect(runTemplate("approval", "org-1")).rejects.toThrow();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});
