/**
 * ChatTab — a streamed reply in a brand-new conversation stays visible.
 *
 * Regression: the stream's conv_id event switches activeConv. Loading that
 * conversation's messages then returned only the user message (the reply is
 * saved when the stream ends) and replaced the on-screen messages, wiping the
 * streaming reply until the conversation was reopened. A stream now owns its
 * new conversation's local messages, so history is not refetched mid-stream.
 */
import { render, screen, fireEvent, waitFor, act } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import i18n from "../../../../i18n";
import { ToastCtx } from "../../../../contexts/toast";

const apiJSON = vi.fn();
vi.mock("../../../../utils/api", () => ({
  apiJSON: (...args: unknown[]) => apiJSON(...args),
  // The stream request goes through apiFetch; hand it to the stubbed fetch.
  apiFetch: (path: string, init?: RequestInit) => fetch(path, init),
  authH: () => ({ "Content-Type": "application/json" }),
  API: "",
  APIError: class extends Error {},
}));

import { ChatTab } from "../ChatTab";

function sse(...events: unknown[]) {
  const body = events.map(e => `data: ${JSON.stringify(e)}\n\n`).join("");
  return new Response(new ReadableStream({
    start(controller) {
      controller.enqueue(new TextEncoder().encode(body));
      controller.close();
    },
  }), { status: 200, headers: { "Content-Type": "text/event-stream" } });
}

let resolveLoad: (v: unknown) => void = () => {};

beforeEach(async () => {
  // jsdom has no layout, so it doesn't implement scrollIntoView.
  Element.prototype.scrollIntoView = vi.fn();
  await i18n.changeLanguage("en");
  sessionStorage.clear();
  apiJSON.mockReset();
  apiJSON.mockImplementation((path: string) => {
    if (path.startsWith("/api/conversations?")) return Promise.resolve([]);
    if (path.endsWith("/messages")) {
      // The server copy has only the user message; resolve it after the
      // reply has streamed in, as in production.
      return new Promise(resolve => { resolveLoad = resolve; });
    }
    return Promise.resolve({});
  });
  vi.stubGlobal("fetch", vi.fn(async () => sse(
    { type: "conv_id", conv_id: "c-1" },
    { type: "delta", text: "Here is the weekly plan." },
    { type: "done" },
  )));
});

afterEach(() => vi.unstubAllGlobals());

describe("ChatTab — streaming into a new conversation", () => {
  it("keeps the streamed reply after the conversation's messages load", async () => {
    render(<ToastCtx.Provider value={vi.fn()}><ChatTab agents={[]} projects={[]} /></ToastCtx.Provider>);
    fireEvent.change(screen.getByLabelText(/^Message…/), { target: { value: "Plan the week" } });
    fireEvent.click(screen.getByRole("button", { name: /^Send/ }));

    await screen.findByText(/Here is the weekly plan\./);
    // Even if a history load were in flight, resolving it with the
    // server's user-only copy must not replace the streamed reply.
    await act(async () => {
      resolveLoad([{ id: "u-1", role: "user", content: "Plan the week" }]);
      await Promise.resolve();
    });

    await waitFor(() => expect(screen.getByText(/Here is the weekly plan\./)).toBeInTheDocument());
    expect(apiJSON).not.toHaveBeenCalledWith("/api/conversations/c-1/messages");
    expect(screen.getByText("Plan the week")).toBeInTheDocument();
  });
});

it("keeps chat available when conversation history is not an array", async () => {
  apiJSON.mockResolvedValueOnce({ conversations: [] });
  render(<ToastCtx.Provider value={vi.fn()}><ChatTab agents={[]} projects={[]} /></ToastCtx.Provider>);
  expect(await screen.findByText(/Failed to load conversations/)).toBeVisible();
  expect(screen.getByLabelText(/^Message…/)).toBeVisible();
});
