import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const refreshOrgs = vi.fn();
const org = { id: "248feaf3-0000-4000-8000-000000000001", name: "Acme", slug: "acme", kind: "organization", plan: "free", created_at: "2026-01-01", my_role: "owner" };
const state = { orgs: [org], currentOrgId: org.id as string | null, loadError: false };

vi.mock("../../../contexts/OrgContext", () => ({
  useOrg: () => ({ ...state, currentOrg: null, loading: false, setCurrentOrgId: vi.fn(), refreshOrgs, createOrg: vi.fn() }),
}));
vi.mock("../../../contexts/toast", () => ({ useToast: () => vi.fn() }));
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (k: string) => k }) }));
vi.mock("../../../shared/utils/api", () => ({
  apiFetch: vi.fn().mockResolvedValue({ ok: true }),
  parseJSON: vi.fn().mockResolvedValue({ activity: [] }),
}));
const copyText = vi.hoisted(() => vi.fn().mockResolvedValue(undefined));
vi.mock("../../../shared/utils/clipboard", () => ({ copyText }));

import { OrganizationsPage } from "../OrganizationsPage";

describe("OrganizationsPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    Object.assign(state, { orgs: [org], currentOrgId: org.id, loadError: false });
  });

  it("shows the active organization's ID and copies it", async () => {
    render(<OrganizationsPage />);
    expect(screen.getByText(org.id)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "orgCard.copyId" }));
    await waitFor(() => expect(copyText).toHaveBeenCalledWith(org.id));
  });

  it("reports a failed load instead of saying there are no organizations", () => {
    Object.assign(state, { orgs: [], currentOrgId: null, loadError: true });
    render(<OrganizationsPage />);
    expect(screen.getByRole("alert")).toHaveTextContent("loadError");
    expect(screen.queryByText("empty.title")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "actions.retry" }));
    expect(refreshOrgs).toHaveBeenCalled();
  });

  it("still shows the empty state when the load succeeded with none", () => {
    Object.assign(state, { orgs: [], currentOrgId: null });
    render(<OrganizationsPage />);
    expect(screen.getByText("empty.title")).toBeInTheDocument();
  });
});
