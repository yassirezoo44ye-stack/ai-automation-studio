import { afterEach, describe, expect, it, vi } from "vitest";
import { probeFlowNetwork } from "./flowNetworkProbe";

const origin = "https://flow.example/";
const marker = { schema: "flow.network-probe.v1", service: "flow-frontend" };
const okResponse = () => new Response(JSON.stringify(marker), { status: 200 });

describe("Flow frontend connectivity probe", () => {
  afterEach(() => vi.useRealTimers());
  it("requires a fresh verified response and omits account credentials", async () => {
    const fetcher = vi.fn<typeof fetch>(async () => okResponse());
    const first = await probeFlowNetwork(origin, new AbortController(), fetcher);
    const second = await probeFlowNetwork(origin, new AbortController(), fetcher);
    expect(first.status).toBe("reachable");
    expect(second.status).toBe("reachable");
    const [url, options] = fetcher.mock.calls[0];
    expect(String(url)).toMatch(/^https:\/\/flow\.example\/flow-network-probe\.json\?probe=/);
    expect(String(url)).not.toBe(String(fetcher.mock.calls[1][0]));
    expect(options).toMatchObject({ cache: "no-store", credentials: "omit", redirect: "error", method: "GET" });
  });
  it("does not accept an HTTP error or the wrong service marker", async () => {
    const failed = await probeFlowNetwork(origin, new AbortController(), async () => new Response("{}", { status: 503 }));
    const wrong = await probeFlowNetwork(origin, new AbortController(), async () => new Response(JSON.stringify({ ...marker, service: "wrong" })));
    expect(failed).toEqual({ status: "unverified", reason: "unexpected" });
    expect(wrong).toEqual({ status: "unverified", reason: "unexpected" });
  });
  it("handles fetch rejection and malformed or captive portal HTML without claiming offline or online", async () => {
    const rejected = await probeFlowNetwork(origin, new AbortController(), async () => { throw new TypeError("network"); });
    const html = await probeFlowNetwork(origin, new AbortController(), async () => new Response("<html>Login</html>"));
    expect(rejected.status).toBe("unverified");
    expect(html.status).toBe("unverified");
  });
  it("aborts a slow request at the deadline", async () => {
    vi.useFakeTimers();
    const controller = new AbortController();
    const pending = probeFlowNetwork(origin, controller, async (_url, opts) =>
      new Promise<Response>((_resolve, reject) => opts?.signal?.addEventListener("abort", () => reject(new Error("abort")))));
    await vi.advanceTimersByTimeAsync(8000);
    expect(controller.signal.aborted).toBe(true);
    expect(await pending).toEqual({ status: "unverified", reason: "timeout" });
  });
});
