import { beforeEach, expect, it, vi } from "vitest";
import { apiFetch } from "../../utils/api";
import type * as ApiModule from "../../utils/api";
import { agentOsApi } from "./api";

vi.mock("../../utils/api", async original => ({ ...await original<typeof ApiModule>(), apiFetch: vi.fn() }));
beforeEach(() => vi.resetAllMocks());

it("uses the shared authenticated client for the agent inventory and actions", async () => {
  vi.mocked(apiFetch).mockImplementation(async () => Response.json({ agents: [] }));
  const controller = new AbortController();
  await agentOsApi.agents(controller.signal);
  expect(apiFetch).toHaveBeenCalledWith("/api/agentos/agents", { signal: controller.signal });
  await agentOsApi.generate("A helpful agent");
  expect(apiFetch).toHaveBeenLastCalledWith("/api/agentos/generate", {
    method: "POST", body: JSON.stringify({ description: "A helpful agent", agent_name: undefined }),
  });
});

it("propagates failed inventory requests", async () => {
  vi.mocked(apiFetch).mockResolvedValue(Response.json({ detail: "Forbidden" }, { status: 403 }));
  await expect(agentOsApi.agents()).rejects.toThrow();
});
