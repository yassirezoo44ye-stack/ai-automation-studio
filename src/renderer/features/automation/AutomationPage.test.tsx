import { beforeEach, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { AutomationPage } from "./AutomationPage";
import { apiFetch } from "../../utils/api";
import type * as ApiModule from "../../utils/api";
import i18n from "../../i18n";
const toast = vi.hoisted(() => vi.fn());
vi.mock("../../contexts/toast", () => ({ useToast: () => toast }));
vi.mock("../../utils/api", async original => ({ ...await original<typeof ApiModule>(), apiFetch: vi.fn() }));
const org = vi.hoisted(() => ({ currentOrgId: "org-1" as string | null, orgs: [{ id: "org-1" }] as { id: string }[] }));
vi.mock("../../contexts/OrgContext", () => ({ useOrg: () => ({ currentOrgId: org.currentOrgId, orgs: org.orgs, loading: false }) }));
const setPage = vi.hoisted(() => vi.fn());
vi.mock("../../contexts/app", () => ({ useAppContext: () => ({ setPage }) }));
let failMutation = true;
let taskStatus = "pending";
beforeEach(async () => {
  window.history.replaceState(null, "", "/automation");
  vi.resetAllMocks(); failMutation = true; taskStatus = "pending"; await i18n.changeLanguage("en");
  org.currentOrgId = "org-1"; org.orgs = [{ id: "org-1" }];
  vi.mocked(apiFetch).mockImplementation(async (path, options) => {
    if (options?.method) {
      if (!failMutation && options.method === "PUT") taskStatus = JSON.parse(String(options.body)).status;
      return new Response(null, { status: failMutation ? 403 : 204 });
    }
    const body = path.startsWith("/api/tasks") ? { tasks: [{ id: "t-1", title: "Keep this task", status: taskStatus, priority: "medium", created_at: "2026-11-01T08:00:00Z" }] } : path === "/api/automation-runs/pending-approvals" ? { approvals: [] } : path.startsWith("/api/automation-runs") ? { items: [] } : [];
    return new Response(JSON.stringify(body), { status: 200 });
  });
});
it("keeps a task pending and reports a rejected update", async () => {
  render(<AutomationPage />); await screen.findByText("Keep this task");
  fireEvent.click(screen.getByRole("button", { name: "Mark done" }));
  await waitFor(() => expect(toast).toHaveBeenCalledWith("Task update failed. Your task was kept.", "err"));
  expect(screen.getByRole("button", { name: "Mark done" })).toBeInTheDocument();
});
it("keeps a task visible and reports a rejected delete", async () => {
  render(<AutomationPage />); await screen.findByText("Keep this task");
  fireEvent.click(screen.getByTitle("Delete"));
  await waitFor(() => expect(toast).toHaveBeenCalledWith("Task deletion failed. Your task was kept.", "err"));
  expect(screen.getByText("Keep this task")).toBeInTheDocument();
});
it("updates a task after the server accepts it", async () => {
  failMutation = false; render(<AutomationPage />); await screen.findByText("Keep this task");
  fireEvent.click(screen.getByRole("button", { name: "Mark done" }));
  await screen.findByRole("button", { name: "Mark pending" });
});


it("opens the completed run requested by a notification instead of the tasks tab", async () => {
  window.history.replaceState(null, "", "/automation?run=completed-123");
  const original = vi.mocked(apiFetch).getMockImplementation()!;
  vi.mocked(apiFetch).mockImplementation(async (path, options) => path === "/api/automation-runs/completed-123"
    ? Response.json({ run_id: "completed-123", name: "Saved workflow result", status: "completed", steps: [{ step_id: "result", name: "Write result", status: "completed", result: "Verified output" }] })
    : original(path, options));
  render(<AutomationPage />);
  expect(await screen.findByText("Saved workflow result")).toBeInTheDocument();
  expect(screen.getByText("Verified output")).toBeInTheDocument();
  expect(screen.getByRole("tab", { name: "Workflows" })).toHaveAttribute("aria-selected", "true");
  fireEvent.click(screen.getByRole("button", { name: "Close details" }));
  expect(window.location.search).toBe("");
  expect(screen.queryByText("Saved workflow result")).not.toBeInTheDocument();
});

it("shows an error for a notification run the user cannot read", async () => {
  window.history.replaceState(null, "", "/automation?run=private-run");
  const original = vi.mocked(apiFetch).getMockImplementation()!;
  vi.mocked(apiFetch).mockImplementation(async (path, options) => path === "/api/automation-runs/private-run"
    ? Response.json({ detail: "Not found" }, { status: 404 }) : original(path, options));
  render(<AutomationPage />);
  expect(await screen.findByText("Could not load this run. Retry or check your access.")).toBeInTheDocument();
});

it("shows the organization prompt instead of failing when the account has no organization", async () => {
  org.currentOrgId = null; org.orgs = [];
  render(<AutomationPage />); await screen.findByText("Keep this task");
  fireEvent.click(screen.getByRole("tab", { name: /Workflows/ }));
  expect(await screen.findByText("No organization selected")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Go to Organizations" }));
  expect(setPage).toHaveBeenCalledWith("organizations");
  const calledRuns = vi.mocked(apiFetch).mock.calls.some(([path]) => String(path).startsWith("/api/automation-runs"));
  expect(calledRuns).toBe(false);
  expect(toast).not.toHaveBeenCalledWith(expect.anything(), "err");
});

it("shows a retryable error instead of claiming no approvals when loading fails", async () => {
  const original = vi.mocked(apiFetch).getMockImplementation()!;
  let failLoad = true;
  vi.mocked(apiFetch).mockImplementation(async (path, options) => {
    if (path === "/api/automation-runs/pending-approvals") {
      return failLoad
        ? Response.json({ detail: "Forbidden" }, { status: 403 })
        : Response.json({ approvals: [{ run_id: "run-1", step_id: "step-1", step_name: "Review invoice" }] });
    }
    return original(path, options);
  });

  render(<AutomationPage />);
  fireEvent.click(screen.getByRole("tab", { name: "Workflows" }));

  expect(await screen.findByText("Could not load pending approvals. Retry or check your access.")).toBeInTheDocument();
  expect(screen.queryByText("No pending approvals.")).not.toBeInTheDocument();

  failLoad = false;
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(await screen.findByText("Review invoice")).toBeInTheDocument();
});

it("retries failed task loads without presenting an empty list", async () => {
  const original = vi.mocked(apiFetch).getMockImplementation()!;
  let fail = true;
  vi.mocked(apiFetch).mockImplementation(async (path, options) =>
    String(path).startsWith("/api/tasks?") && fail
      ? Response.json({}, { status: 503 }) : original(path, options));
  render(<AutomationPage />);
  expect(await screen.findByRole("alert")).toHaveTextContent("Could not load tasks");
  fail = false;
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(await screen.findByText("Keep this task")).toBeInTheDocument();
});

it("opens a recent run and shows its recorded output", async () => {
  const original = vi.mocked(apiFetch).getMockImplementation()!;
  vi.mocked(apiFetch).mockImplementation(async (path, options) => {
    if (String(path).startsWith("/api/automation-runs?"))
      return Response.json({ items: [{ run_id: "run-1", name: "Saved workflow", status: "completed" }] });
    if (path === "/api/automation-runs/run-1")
      return Response.json({ run_id: "run-1", name: "Saved workflow", status: "completed",
        steps: [{ step_id: "s1", name: "Result", status: "completed", result: "Recorded output" }] });
    return original(path, options);
  });
  render(<AutomationPage />);
  fireEvent.click(screen.getByRole("tab", { name: "Workflows" }));
  fireEvent.click(await screen.findByRole("button", { name: "View run: Saved workflow" }));
  expect(await screen.findByText("Recorded output")).toBeInTheDocument();
  expect(window.location.search).toBe("?run=run-1");
});

it("discards an earlier organization's response after switching organizations", async () => {
  const original = vi.mocked(apiFetch).getMockImplementation()!;
  let resolveOld!: (response: Response) => void;
  let oldSignal: AbortSignal | null | undefined;
  const old = new Promise<Response>(resolve => { resolveOld = resolve; });
  vi.mocked(apiFetch).mockImplementation(async (path, options) => {
    if (String(path).startsWith("/api/automation-runs?")) {
      if (org.currentOrgId === "org-1") {
        oldSignal = options?.signal;
        return old;
      }
      return Response.json({ items: [{ run_id: "new-run", name: "New organization run", status: "completed" }] });
    }
    return original(path, options);
  });
  const view = render(<AutomationPage />);
  fireEvent.click(screen.getByRole("tab", { name: "Workflows" }));
  await waitFor(() => expect(oldSignal).toBeDefined());
  org.currentOrgId = "org-2";
  view.rerender(<AutomationPage />);
  expect(await screen.findByRole("button", { name: "View run: New organization run" })).toBeInTheDocument();
  expect(oldSignal?.aborted).toBe(true);
  await act(async () => resolveOld(Response.json({ items: [{ run_id: "old-run", name: "Old organization run", status: "completed" }] })));
  expect(screen.queryByRole("button", { name: "View run: Old organization run" })).not.toBeInTheDocument();
});

it("prevents duplicate task updates while the first request is pending", async () => {
  const original = vi.mocked(apiFetch).getMockImplementation()!;
  let resolveUpdate!: (response: Response) => void;
  const pending = new Promise<Response>(resolve => { resolveUpdate = resolve; });
  let updates = 0;
  vi.mocked(apiFetch).mockImplementation(async (path, options) => {
    if (options?.method === "PUT") { updates++; return pending; }
    return original(path, options);
  });
  render(<AutomationPage />);
  const button = await screen.findByRole("button", { name: "Mark done" });
  fireEvent.click(button);
  fireEvent.click(button);
  expect(button).toBeDisabled();
  expect(updates).toBe(1);
  await act(async () => resolveUpdate(Response.json({})));
});
