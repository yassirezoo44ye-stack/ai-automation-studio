import { beforeEach, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { AutomationPage } from "./AutomationPage";
import { apiFetch } from "../../utils/api";
import type * as ApiModule from "../../utils/api";
import i18n from "../../i18n";
const toast = vi.hoisted(() => vi.fn());
vi.mock("../../contexts/toast", () => ({ useToast: () => toast }));
vi.mock("../../utils/api", async original => ({ ...await original<typeof ApiModule>(), apiFetch: vi.fn() }));
let failMutation = true;
beforeEach(async () => {
  window.history.replaceState(null, "", "/automation");
  vi.resetAllMocks(); failMutation = true; await i18n.changeLanguage("en");
  vi.mocked(apiFetch).mockImplementation(async (path, options) => {
    if (options?.method) return new Response(null, { status: failMutation ? 403 : 204 });
    const body = path.startsWith("/api/tasks") ? { tasks: [{ id: "t-1", title: "Keep this task", status: "pending", priority: "medium", created_at: "2026-11-01T08:00:00Z" }] } : path.startsWith("/api/automation-runs") ? { items: [] } : [];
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

it("lists finished runs, not only running ones", async () => {
  const original = vi.mocked(apiFetch).getMockImplementation()!;
  vi.mocked(apiFetch).mockImplementation(async (path, options) => path.startsWith("/api/automation-runs?")
    ? Response.json({ items: [{ run_id: "r-1", name: "sequential", status: "completed", created_at: "2026-11-29T12:00:00Z" }] })
    : original(path, options));
  render(<AutomationPage />);
  fireEvent.click(screen.getByRole("tab", { name: "Workflows" }));
  expect(await screen.findByText("Recent workflow runs")).toBeInTheDocument();
  expect(await screen.findByText("Completed")).toBeInTheDocument();
  expect(screen.getAllByText("Sequential Pipeline")).toHaveLength(2); // template card + run row
  const listCalls = vi.mocked(apiFetch).mock.calls.map(c => c[0]).filter(p => p.startsWith("/api/automation-runs?"));
  expect(listCalls.length).toBeGreaterThan(0);
  expect(listCalls.every(p => !p.includes("status=running"))).toBe(true);
});

it("starts a template as a real built-in workflow", async () => {
  const original = vi.mocked(apiFetch).getMockImplementation()!;
  vi.mocked(apiFetch).mockImplementation(async (path, options) => path === "/api/automation-runs" && options?.method === "POST"
    ? Response.json({ run_id: "abcdef12-3456", status: "pending" }, { status: 202 })
    : original(path, options));
  render(<AutomationPage />);
  fireEvent.click(screen.getByRole("tab", { name: "Workflows" }));
  fireEvent.click((await screen.findAllByRole("button", { name: "▶ Run" }))[2]);
  await waitFor(() => expect(toast).toHaveBeenCalledWith("Workflow started — run_id: abcdef12", "ok"));
  const post = vi.mocked(apiFetch).mock.calls.find(c => c[0] === "/api/automation-runs" && c[1]?.method === "POST")!;
  expect(JSON.parse(String(post[1]!.body))).toMatchObject({ template: "approval" });
});
