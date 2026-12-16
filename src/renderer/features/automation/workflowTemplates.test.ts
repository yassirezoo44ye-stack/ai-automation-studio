import { beforeEach, expect, it, vi } from "vitest";
import { apiFetch } from "../../utils/api";
import type * as ApiModule from "../../utils/api";
import { runTemplate } from "./workflowTemplates";

vi.mock("../../utils/api", async original => ({ ...await original<typeof ApiModule>(), apiFetch: vi.fn() }));
beforeEach(() => vi.resetAllMocks());

it("pins every request to the selected organization", async () => {
  vi.mocked(apiFetch).mockImplementation(async path => {
    if (path.startsWith("/api/automations?")) return Response.json({ items: [] });
    if (path === "/api/automations") return Response.json({ id: "definition-1" }, { status: 201 });
    return Response.json({ run_id: "run-1" }, { status: 202 });
  });
  const controller = new AbortController();
  expect(await runTemplate("sequential", "org-1", controller.signal)).toBe("run-1");
  expect(vi.mocked(apiFetch)).toHaveBeenCalledTimes(3);
  for (const [, request] of vi.mocked(apiFetch).mock.calls) {
    expect(new Headers(request?.headers).get("X-Organization-Id")).toBe("org-1");
    expect(request?.signal).toBe(controller.signal);
  }
});

it("does not create or start a workflow after the organization is switched", async () => {
  const controller = new AbortController();
  vi.mocked(apiFetch).mockImplementation(async () => {
    controller.abort();
    return Response.json({ items: [] });
  });
  await expect(runTemplate("approval", "org-1", controller.signal)).rejects.toThrow();
  expect(vi.mocked(apiFetch)).toHaveBeenCalledTimes(1);
});
