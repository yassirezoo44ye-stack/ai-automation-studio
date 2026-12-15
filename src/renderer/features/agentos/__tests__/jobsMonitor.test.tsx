import { beforeEach, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { apiFetch } from "../../../utils/api";
import i18n from "../../../i18n";
import { JobsMonitor } from "../AgentOSPage";

vi.mock("../../../utils/api", () => ({ apiFetch: vi.fn() }));
vi.mock("../../../contexts/toast", () => ({ useToast: () => vi.fn() }));

beforeEach(async () => {
  vi.clearAllMocks();
  await i18n.changeLanguage("en");
});

it("shows a load error instead of an empty queue and retries", async () => {
  let failJobs = true;
  vi.mocked(apiFetch).mockImplementation(async path => {
    if (path === "/api/jobs") {
      return failJobs
        ? new Response(JSON.stringify({ detail: "Unauthorized" }), { status: 401 })
        : Response.json({ jobs: [{ job_id: "job-12345678", kind: "build", status: "completed", progress: 100, created_at: "2026-12-15T10:00:00Z" }] });
    }
    return Response.json({ total: 1, active: 0, dead: 0, counts: { completed: 1 } });
  });

  render(<JobsMonitor />);

  expect(await screen.findByRole("alert")).toHaveTextContent(/Could not load jobs/);
  expect(screen.queryByText(/No jobs yet/)).not.toBeInTheDocument();

  failJobs = false;
  fireEvent.click(screen.getByRole("button", { name: "Refresh jobs" }));
  expect(await screen.findByText("build")).toBeInTheDocument();
});
