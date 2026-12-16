import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { agentOsApi } from "./api";

const session = window as unknown as Record<string, string | undefined>;
let previousToken: string | undefined;
let previousOrg: string | undefined;

beforeEach(() => {
  previousToken = session.__flow_access_token;
  previousOrg = session.__flow_org_id;
  session.__flow_access_token = "test-access-token";
  session.__flow_org_id = "org-1";
});

afterEach(() => {
  session.__flow_access_token = previousToken;
  session.__flow_org_id = previousOrg;
  vi.unstubAllGlobals();
});

it("sends the current session and organization with inventory and action requests", async () => {
  const fetchMock = vi.fn(async () => Response.json({ agents: [], status: "created" }));
  vi.stubGlobal("fetch", fetchMock);
  const controller = new AbortController();
  await agentOsApi.agents(controller.signal);
  await agentOsApi.generate("A helpful agent");
  expect(fetchMock).toHaveBeenCalledTimes(2);
  const [url, inventory] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
  expect(url.endsWith("/api/agentos/agents")).toBe(true);
  expect(inventory.signal).toBe(controller.signal);
  for (const [, init] of fetchMock.mock.calls as unknown as [string, RequestInit][]) {
    const headers = new Headers(init.headers);
    expect(headers.get("Authorization")).toBe("Bearer test-access-token");
    expect(headers.get("X-Organization-Id")).toBe("org-1");
  }
  const [actionUrl, action] = fetchMock.mock.calls[1] as unknown as [string, RequestInit];
  expect(actionUrl.endsWith("/api/agentos/generate")).toBe(true);
  expect(action.method).toBe("POST");
  expect(JSON.parse(String(action.body)).description).toBe("A helpful agent");
});

it("propagates failed inventory requests", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ detail: "Forbidden" }, { status: 403 })));
  await expect(agentOsApi.agents()).rejects.toThrow();
});
