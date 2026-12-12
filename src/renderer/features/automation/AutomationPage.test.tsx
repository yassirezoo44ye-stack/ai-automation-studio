import { beforeEach, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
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
beforeEach(async () => {
  window.history.replaceState(null, "", "/automation");
  vi.resetAllMocks(); failMutation = true; await i18n.changeLanguage("en");
  org.currentOrgId = "org-1"; org.orgs = [{ id: "org-1" }];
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

it("opens the exact saved task, without treating a check on its status as a workflow run", async () => {
  const taskId = "98765432-6543-4321-a231-987654321234";
  window.history.replaceState(null, "", `/automation?task=${taskId}`);
  const original = vi.mocked(apiFetch).getMockImplementation()!;
  vi.mocked(apiFetch).mockImplementation(async (path, options) => path.startsWith("/api/tasks")
    ? Response.json({ tasks: [
      { id: taskId, title: "Saved follow-up", status: "pending", priority: "medium" },
      { id: "different", title: "Unrelated task", status: "pending", priority: "medium" },
    ] }) : original(path, options));
  render(<AutomationPage />);
  expect(await screen.findByText("Saved follow-up")).toBeInTheDocument();
  expect(screen.queryByText("Unrelated task")).not.toBeInTheDocument();
  expect(apiFetch).not.toHaveBeenCalledWith(expect.any(String), expect.objectContaining({ method: "POST" }));
  fireEvent.click(screen.getByRole("button", { name: "Show all tasks" }));
  expect(window.location.search).toBe("");
  expect(screen.getByText("Unrelated task")).toBeInTheDocument();
});

it("distinguishes an unavailable task link from an empty task list", async () => {
  window.history.replaceState(null, "", "/automation?task=98765432-6543-4321-a231-987654321234");
  render(<AutomationPage />);
  expect(await screen.findByText("This task is unavailable.")).toBeInTheDocument();
  expect(screen.queryByText("Keep this task")).not.toBeInTheDocument();
});
