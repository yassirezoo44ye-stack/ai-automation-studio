import { beforeEach, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { TeamsPage } from "./TeamsPage";
import { apiFetch } from "../../shared/utils/api";
import type * as ApiModule from "../../shared/utils/api";
import i18n from "../../i18n";

const state = vi.hoisted(() => ({ orgId: "org1" }));
const toast = vi.hoisted(() => vi.fn());
vi.mock("../../contexts/toast", () => ({ useToast: () => toast }));
vi.mock("../../contexts/OrgContext", () => ({
  useOrg: () => ({ currentOrgId: state.orgId, currentOrg: { id: state.orgId, name: state.orgId }, orgs: [] }),
}));
vi.mock("../../shared/hooks/useOrgPresence", () => ({ useOrgPresence: () => ({ isOnline: () => false }) }));
vi.mock("./components/TeamChatPanel", () => ({ TeamChatPanel: () => null }));
vi.mock("../../shared/utils/api", async original => ({ ...await original<typeof ApiModule>(), apiFetch: vi.fn() }));

const member = { user_id: "u1", name: "Alice", email: "alice@example.com", role: "viewer", joined_at: "2026-01-01" };
const team = { id: "t1", organization_id: "org1", name: "Team One", description: null, created_at: "2026-01-01", updated_at: "2026-01-01" };

function responseFor(path: string) {
  if (path.endsWith("/teams/t1/members")) return Response.json({ members: [] });
  if (path.endsWith("/teams")) return Response.json({ teams: [team] });
  if (path.endsWith("/members")) return Response.json({ members: [member] });
  return Response.json({});
}

beforeEach(async () => {
  vi.resetAllMocks();
  state.orgId = "org1";
  await i18n.changeLanguage("en");
  vi.mocked(apiFetch).mockImplementation(async path => responseFor(String(path)));
});

it("shows a retry instead of an empty team when member loading fails", async () => {
  let fail = true;
  vi.mocked(apiFetch).mockImplementation(async path => {
    if (String(path).endsWith("/teams/t1/members")) {
      if (fail) return Response.json({}, { status: 503 });
      return Response.json({ members: [{ ...member, name: "Team Alice" }] });
    }
    return responseFor(String(path));
  });
  render(<TeamsPage />);
  await screen.findByText("Team One");
  fireEvent.click(screen.getByRole("button", { name: "Members" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Could not load team members");
  expect(screen.queryByText("No members in this team yet.")).not.toBeInTheDocument();
  fail = false;
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(await screen.findByText("Team Alice")).toBeInTheDocument();
});

it("reports a successful addition even if refreshing the member list fails", async () => {
  let added = false;
  vi.mocked(apiFetch).mockImplementation(async (path, options) => {
    if (String(path).endsWith("/teams/t1/members")) {
      if (options?.method === "POST") { added = true; return Response.json({ user_id: "u1" }); }
      if (added) return Response.json({}, { status: 503 });
    }
    return responseFor(String(path));
  });
  render(<TeamsPage />);
  await screen.findByText("Team One");
  fireEvent.click(screen.getByRole("button", { name: "Members" }));
  await screen.findByText("No members in this team yet.");
  const teamPanel = screen.getByText("No members in this team yet.").parentElement!;
  fireEvent.change(within(teamPanel).getByRole("combobox"), { target: { value: "u1" } });
  fireEvent.click(screen.getByRole("button", { name: "Add" }));
  await waitFor(() => expect(toast).toHaveBeenCalledWith("Member added to team", "ok"));
  expect(await screen.findByRole("alert")).toHaveTextContent("Could not load team members");
  expect(screen.queryByRole("button", { name: "Add" })).not.toBeInTheDocument();
  expect(toast).not.toHaveBeenCalledWith("Failed to add member", "err");
});

it("ignores a previous organization's pending team members after switching", async () => {
  let resolveOld!: (value: Response) => void;
  const pending = new Promise<Response>(resolve => { resolveOld = resolve; });
  vi.mocked(apiFetch).mockImplementation(async path => {
    const p = String(path);
    if (p === "/api/orgs/org1/teams/t1/members") return pending;
    if (p === "/api/orgs/org2/teams") return Response.json({ teams: [{ ...team, id: "t2", name: "Team Two" }] });
    if (p === "/api/orgs/org2/teams/t2/members") return Response.json({ members: [{ ...member, name: "New member" }] });
    return responseFor(p);
  });
  const view = render(<TeamsPage />);
  await screen.findByText("Team One");
  fireEvent.click(screen.getByRole("button", { name: "Members" }));
  state.orgId = "org2";
  view.rerender(<TeamsPage />);
  await screen.findByText("Team Two");
  fireEvent.click(screen.getByRole("button", { name: "Members" }));
  await screen.findByText("New member");
  await act(async () => { resolveOld(Response.json({ members: [{ ...member, name: "Old member" }] })); await pending; });
  expect(screen.queryByText("Old member")).not.toBeInTheDocument();
  expect(screen.getByText("New member")).toBeInTheDocument();
});
