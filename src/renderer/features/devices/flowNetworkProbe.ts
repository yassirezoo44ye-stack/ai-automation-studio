export type FlowNetworkResult =
  | { status: "reachable"; elapsedMs: number }
  | { status: "unverified"; reason: "timeout" | "unexpected" | "failed" };

// A real HTTPS request to a fixed public Flow asset; no account data, tokens,
// device IDs or arbitrary hosts. This checks only the frontend, not AI/backend.
export async function probeFlowNetwork(
  baseUrl: string,
  controller = new AbortController(),
  request: typeof fetch = fetch,
): Promise<FlowNetworkResult> {
  const url = new URL("flow-network-probe.json", baseUrl);
  // Unique URL also defeats cache fallback in older installed service workers.
  url.searchParams.set("probe", globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random()}`);
  let timedOut = false;
  const timer = setTimeout(() => { timedOut = true; controller.abort(); }, 8000);
  const started = performance.now();
  try {
    const response = await request(url, {
      method: "GET", cache: "no-store", credentials: "omit",
      redirect: "error", signal: controller.signal,
    });
    if (!response.ok) return { status: "unverified", reason: "unexpected" };
    const body: unknown = await response.json();
    if (!body || typeof body !== "object" || !("schema" in body) ||
        body.schema !== "flow.network-probe.v1" || !("service" in body) || body.service !== "flow-frontend") {
      return { status: "unverified", reason: "unexpected" };
    }
    if (controller.signal.aborted) return { status: "unverified", reason: timedOut ? "timeout" : "failed" };
    return { status: "reachable", elapsedMs: Math.max(0, Math.round(performance.now() - started)) };
  } catch {
    return { status: "unverified", reason: timedOut ? "timeout" : "failed" };
  } finally {
    clearTimeout(timer);
  }
}
