import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { WorkforcePage } from "./WorkforcePage";
import { apiFetch } from "../../shared/utils/api";
const scope = vi.hoisted(() => ({ org: "org-a", user: "user-a" }));
vi.mock("../../contexts/OrgContext", () => ({ useOrg: () => ({ currentOrgId: scope.org }) }));
vi.mock("../../contexts/AuthContext", () => ({ useAuth: () => ({ user: { id: scope.user } }) }));
vi.mock("../../shared/utils/api", () => ({ apiFetch: vi.fn() }));
const translation = vi.hoisted(() => ({ t: (key: string) => key, i18n: { language: "en", dir: () => "ltr" } }));
vi.mock("react-i18next", () => ({ useTranslation: () => translation }));
const source = "Check the product name before handing it to the customer.";
const output = { sections: [source], questions: [{ prompt: "What should you check?", options: ["Name", "Nothing"] }] };
const ready = { id: "run-1", kind: "ready", title: "Store onboarding", created_at: "2026-12-01T09:00:00Z", fingerprint: "version-12345", output };
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
beforeEach(() => {
  vi.resetAllMocks(); scope.org = "org-a"; scope.user = "user-a";
  vi.mocked(apiFetch).mockImplementation(async path => path === "/api/workforce/runs" ? json({ items: [] }) : json(ready));
});
function fillReady() {
  const form = within(screen.getByRole("region", { name: "ready.name" }));
  fireEvent.change(form.getByLabelText("runTitle"), { target: { value: ready.title } });
  fireEvent.change(form.getByLabelText("source"), { target: { value: source } });
  fireEvent.change(form.getByLabelText("question"), { target: { value: "What should you check?" } });
  fireEvent.change(form.getByLabelText("options"), { target: { value: "Name\nNothing" } });
  fireEvent.change(form.getByLabelText("correct"), { target: { value: "1" } });
  fireEvent.change(form.getByLabelText("evidence"), { target: { value: source } });
}
it("creates training and saves a server-confirmed knowledge-check result", async () => {
  vi.mocked(apiFetch).mockImplementation(async path => path === "/api/workforce/runs" ? json({ items: [] }) : path.endsWith("/attempts") ? json({ saved: true, result: { score: 100, checks: [{ prompt: "What should you check?", correct: true, answer: "Name", evidence: source }] } }) : json(ready));
  render(<WorkforcePage />); fillReady();
  fireEvent.submit(screen.getByRole("button", { name: "ready.action" }).closest("form")!);
  await screen.findByRole("article", { name: "result" });
  const create = vi.mocked(apiFetch).mock.calls.find(([p]) => p === "/api/workforce/ready")!;
  expect(create[1]?.headers).toEqual({ "X-Organization-Id": "org-a" });
  expect(JSON.parse(String(create[1]?.body)).data.questions[0]).toMatchObject({ correct: 0, evidence: source });
  fireEvent.click(screen.getByRole("radio", { name: "Name" }));
  fireEvent.submit(screen.getByRole("button", { name: "checkAnswers" }).closest("form")!);
  await screen.findByText(/answerCorrect/);
  expect(screen.getByText("notCertified")).toBeInTheDocument();
  const attempt = vi.mocked(apiFetch).mock.calls.find(([p]) => p.endsWith("/attempts"))!;
  expect(JSON.parse(String(attempt[1]?.body)).answers).toEqual([0]);
});
it("retains drafts on tab changes and retries failed creation with the same request ID", async () => {
  let failures = 1;
  vi.mocked(apiFetch).mockImplementation(async path => path === "/api/workforce/runs" ? json({ items: [] }) : failures-- > 0 ? json({ detail: "database unavailable" }, 503) : json(ready));
  render(<WorkforcePage />); fillReady();
  fireEvent.click(screen.getByRole("button", { name: "match.name" }));
  fireEvent.click(screen.getByRole("button", { name: "ready.name" }));
  expect(screen.getByLabelText("source")).toHaveValue(source);
  fireEvent.submit(screen.getByRole("button", { name: "ready.action" }).closest("form")!);
  await screen.findByRole("alert");
  fireEvent.submit(screen.getByRole("button", { name: "ready.action" }).closest("form")!);
  await screen.findByRole("article", { name: "result" });
  const bodies = vi.mocked(apiFetch).mock.calls.filter(([p]) => p === "/api/workforce/ready").map(([, o]) => JSON.parse(String(o?.body)));
  expect(bodies).toHaveLength(2); expect(bodies[0].request_id).toBe(bodies[1].request_id);
});
it("posts shift inputs with explicit currency and displays calculated amounts", async () => {
  const csv = "shift_id,worker_id,planned_start,planned_end,actual_start,actual_end,hourly_rate\ns1,w1,2026-12-02T09:00:00Z,2026-12-02T17:00:00Z,2026-12-02T09:00:00Z,2026-12-02T15:00:00Z,12.35";
  vi.mocked(apiFetch).mockImplementation(async path => path === "/api/workforce/runs" ? json({ items: [] }) : json({ ...ready, kind: "audit", output: { shifts: [{ shift_id: "s1", worker_id: "w1", planned_hours: "8.00", actual_hours: "6.00", difference_hours: "-2.00", amount: "74.10", currency: "SAR", flags: ["hours_differ"] }] } }));
  render(<WorkforcePage />); fireEvent.click(screen.getByRole("button", { name: "audit.name" }));
  fireEvent.change(within(screen.getByRole("region", { name: "audit.name" })).getByLabelText("runTitle"), { target: { value: "Shift check" } });
  fireEvent.change(screen.getByLabelText("currency"), { target: { value: "SAR" } });
  fireEvent.change(within(screen.getByRole("region", { name: "audit.name" })).getByLabelText("csv"), { target: { value: csv } });
  fireEvent.submit(screen.getByRole("button", { name: "audit.action" }).closest("form")!);
  await screen.findByText("74.10 SAR");
  const call = vi.mocked(apiFetch).mock.calls.find(([p]) => p === "/api/workforce/audit")!;
  expect(JSON.parse(String(call[1]?.body)).data).toEqual({ currency: "SAR", shifts_csv: csv });
});
it("discards a pending report after an organization switch", async () => {
  let resolve!: (response: Response) => void;
  vi.mocked(apiFetch).mockImplementation(path => path === "/api/workforce/runs" ? Promise.resolve(json({ items: [] })) : new Promise(r => { resolve = r; }));
  const view = render(<WorkforcePage />); fillReady();
  fireEvent.submit(screen.getByRole("button", { name: "ready.action" }).closest("form")!);
  scope.org = "org-b"; view.rerender(<WorkforcePage />);
  await act(async () => { resolve(json(ready)); });
  expect(screen.queryByRole("article", { name: "result" })).not.toBeInTheDocument();
  expect(screen.getByLabelText("source")).toHaveValue("");
});
it("restores a saved report from private history", async () => {
  vi.mocked(apiFetch).mockImplementation(async path => path === "/api/workforce/runs" ? json({ items: [ready] }) : json({ ...ready, last_attempt: { score: 100, checks: [{ prompt: "Question", correct: true, answer: "Name", evidence: source }] } }));
  render(<WorkforcePage />); fireEvent.click(screen.getByText("history"));
  fireEvent.click(await screen.findByRole("button", { name: /Store onboarding/ }));
  await waitFor(() => expect(screen.getByRole("article", { name: "result" })).toBeInTheDocument());
  expect(screen.getByText(/answerCorrect/)).toBeInTheDocument();
});
