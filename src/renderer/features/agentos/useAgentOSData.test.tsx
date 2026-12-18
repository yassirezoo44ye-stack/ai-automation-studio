import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { useAgentOSData } from "./useAgentOSData";

const api = vi.hoisted(() => ({
  agents: vi.fn(), status: vi.fn(), memory: vi.fn(), performance: vi.fn(),
}));
vi.mock("./api", () => ({ agentOsApi: api }));

beforeEach(() => {
  vi.resetAllMocks();
  api.agents.mockResolvedValue({ agents: [{ id: "custom:1", name: "Luffy", avatar: "luffy" }] });
  api.status.mockResolvedValue({ suggestions: [] });
  api.memory.mockResolvedValue({ records: [] });
  api.performance.mockResolvedValue({});
});

it("shows saved agents even when another section fails and retries independently", async () => {
  api.status.mockRejectedValueOnce(new Error("offline"));
  const { result } = renderHook(() => useAgentOSData("org-1"));
  await waitFor(() => expect(result.current.agents.items).toHaveLength(1));
  await waitFor(() => expect(result.current.status.error).toBe(true));
  expect(result.current.agents.items[0].avatar).toBe("luffy");
  act(() => result.current.refresh());
  await waitFor(() => expect(result.current.status.error).toBe(false));
  await waitFor(() => expect(result.current.status.items).toHaveLength(1));
});

it("does not display an earlier organization's agents after switching", async () => {
  let finish!: (value: unknown) => void;
  let signal!: AbortSignal;
  api.agents.mockImplementationOnce((requestSignal: AbortSignal) => {
    signal = requestSignal;
    return new Promise(resolve => { finish = resolve; });
  }).mockResolvedValueOnce({ agents: [{ id: "custom:2", name: "New agent" }] });
  const { result, rerender } = renderHook(({ scope }) => useAgentOSData(scope), {
    initialProps: { scope: "org-1" },
  });
  await waitFor(() => expect(signal).toBeDefined());
  rerender({ scope: "org-2" });
  await waitFor(() => expect(result.current.agents.items[0]?.name).toBe("New agent"));
  expect(signal.aborted).toBe(true);
  await act(async () => { finish({ agents: [{ id: "custom:1", name: "Old agent" }] }); });
  expect(result.current.agents.items[0]?.name).toBe("New agent");
});
