import { describe, it, expect, vi, beforeEach } from "vitest";

vi.mock("../../../utils/api", () => ({ apiFetch: vi.fn() }));
import { apiFetch } from "../../../utils/api";
import {
  loadProjectDesign, saveProjectDesign, DesignPersistenceError, describePersistenceError,
} from "../services/designPersistence";

const json = (status: number, body: unknown) =>
  ({ ok: status >= 200 && status < 300, status, json: async () => body }) as unknown as Response;

beforeEach(() => { vi.mocked(apiFetch).mockReset(); });

describe("loadProjectDesign — bound to the URL's project (P0)", () => {
  it("two projects → two different list requests → two different canvases", async () => {
    vi.mocked(apiFetch).mockImplementation(async (url: string) => {
      if (url.startsWith("/api/design/canvases?")) {
        const pid = new URL(url, "http://x").searchParams.get("project_id");
        return json(200, [{ id: `design-of-${pid}` }]);
      }
      const id = url.split("/").pop()!;
      const pid = id.replace("design-of-", "");
      return json(200, { id, project_id: pid, canvas_json: { tag: pid }, width: 10, height: 10 });
    });
    const a = await loadProjectDesign("proj-A");
    const b = await loadProjectDesign("proj-B");
    expect(a).toMatchObject({ kind: "found", design: { id: "design-of-proj-A", canvas_json: { tag: "proj-A" } } });
    expect(b).toMatchObject({ kind: "found", design: { id: "design-of-proj-B", canvas_json: { tag: "proj-B" } } });
    expect(vi.mocked(apiFetch).mock.calls[0][0]).toBe("/api/design/canvases?limit=1&project_id=proj-A");
  });

  it("an empty project is 'empty' (a new design is legitimate)", async () => {
    vi.mocked(apiFetch).mockResolvedValue(json(200, []));
    expect(await loadProjectDesign("p")).toEqual({ kind: "empty" });
  });

  it.each([401, 403, 404, 500])("list %i THROWS — never reported as an empty project", async (status) => {
    vi.mocked(apiFetch).mockResolvedValue(json(status, {}));
    await expect(loadProjectDesign("p")).rejects.toMatchObject({ status });
  });

  it("network failure throws with status null", async () => {
    vi.mocked(apiFetch).mockRejectedValue(new TypeError("Failed to fetch"));
    await expect(loadProjectDesign("p")).rejects.toMatchObject({ name: "DesignPersistenceError", status: null });
  });

  it("detail failure throws (does not open blank as if it were the original)", async () => {
    vi.mocked(apiFetch)
      .mockResolvedValueOnce(json(200, [{ id: "d1" }]))
      .mockResolvedValueOnce(json(500, {}));
    await expect(loadProjectDesign("p")).rejects.toBeInstanceOf(DesignPersistenceError);
  });

  it("refuses a canvas that belongs to another project", async () => {
    vi.mocked(apiFetch)
      .mockResolvedValueOnce(json(200, [{ id: "d1" }]))
      .mockResolvedValueOnce(json(200, { id: "d1", project_id: "other", canvas_json: {}, width: 1, height: 1 }));
    await expect(loadProjectDesign("mine")).rejects.toMatchObject({ status: 409 });
  });

  it("without a project id keeps the legacy personal-default request", async () => {
    vi.mocked(apiFetch).mockResolvedValue(json(200, []));
    await loadProjectDesign(null);
    expect(vi.mocked(apiFetch).mock.calls[0][0]).toBe("/api/design/canvases?limit=1");
  });
});

describe("saveProjectDesign", () => {
  const payload = { projectId: "proj-A", designId: null, name: "n", canvasJson: {}, thumbnail: null, width: 1, height: 1 };

  it("sends the project id", async () => {
    vi.mocked(apiFetch).mockResolvedValue(json(201, { id: "d9" }));
    expect(await saveProjectDesign(payload)).toEqual({ id: "d9" });
    const body = JSON.parse((vi.mocked(apiFetch).mock.calls[0][1] as RequestInit).body as string);
    expect(body.project_id).toBe("proj-A");
  });

  it("throws on a non-OK response (so autosave never marks it saved)", async () => {
    vi.mocked(apiFetch).mockResolvedValue(json(404, { detail: "Design not found" }));
    await expect(saveProjectDesign(payload)).rejects.toMatchObject({ status: 404 });
  });

  it("describes failures in Arabic, separating permission from connectivity", () => {
    expect(describePersistenceError(new DesignPersistenceError("x", 403), "save")).toMatch(/صلاحية/);
    expect(describePersistenceError(new DesignPersistenceError("x", null), "load")).toMatch(/اتصال/);
  });
});
