import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { apiJSON, apiFetch, org } = vi.hoisted(() => ({ apiJSON: vi.fn(), apiFetch: vi.fn(), org: { currentOrgId: "org-1" } }));
vi.mock("../../../shared/utils/api", () => ({ apiJSON, apiFetch, parseJSON: vi.fn() }));
vi.mock("../../../contexts/OrgContext", () => ({
  useOrg: () => ({ loading: false, currentOrgId: org.currentOrgId }),
}));
vi.mock("../../../contexts/app", () => ({
  useAppContext: () => ({ setPage: vi.fn(), freshProjectEntry: false }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: "en" } }),
}));

import { SaasFactoryPage } from "../SaasFactoryPage";

const summary = {
  id: "failed-project", idea_text: "Video studio project", phase: "FAILED",
  app_builder_app_id: null, flow_creation_id: null, error_message: "Truncated spec",
  started_at: "2026-12-22T00:00:00Z", updated_at: "2026-12-22T00:00:00Z",
  completed_at: null,
};
const detail = { ...summary, checkpoint: { IDEA: { product_name: "Studio" }, BLUEPRINT: {} } };

describe("SaaS project history", () => {
  beforeEach(() => { apiJSON.mockReset(); apiFetch.mockReset(); org.currentOrgId = "org-1"; });

  it("keeps the project visible when deletion is refused", async () => {
    apiJSON.mockResolvedValueOnce({ projects: [summary] }).mockResolvedValueOnce(detail);
    apiFetch.mockResolvedValueOnce(new Response(null, { status: 409 }));
    render(<SaasFactoryPage />);
    fireEvent.click(await screen.findByRole("button", { name: /Video studio project/ }));
    fireEvent.click(await screen.findByRole("button", { name: "pipeline.delete" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("pipeline.deleteWhileRunning");
    expect(screen.getByRole("button", { name: "pipeline.resume" })).toBeVisible();
  });

  it("removes the project after an empty HTTP 204 response", async () => {
    apiJSON.mockResolvedValueOnce({ projects: [summary] }).mockResolvedValueOnce(detail);
    apiFetch.mockResolvedValueOnce(new Response(null, { status: 204 }));
    render(<SaasFactoryPage />);
    fireEvent.click(await screen.findByRole("button", { name: /Video studio project/ }));
    fireEvent.click(await screen.findByRole("button", { name: "pipeline.delete" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "pipeline.resume" })).not.toBeInTheDocument());
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Video studio project/ })).not.toBeInTheDocument();
  });

  it("loads the full failed project before rendering its phases", async () => {
    apiJSON.mockResolvedValueOnce({ projects: [summary] }).mockResolvedValueOnce(detail);
    render(<SaasFactoryPage />);
    fireEvent.click(await screen.findByRole("button", { name: /Video studio project/ }));
    expect(await screen.findByRole("button", { name: "pipeline.resume" })).toBeVisible();
    expect(apiJSON).toHaveBeenCalledWith("/api/saas-factory/projects/failed-project");
    expect(screen.getByText("Studio")).toBeVisible();
    expect(screen.getByText(/Truncated spec/)).toBeVisible();
  });

  it("keeps history available after detail loading fails, then reopens the same project", async () => {
    apiJSON.mockResolvedValueOnce({ projects: [summary] })
      .mockRejectedValueOnce(new Error("Temporary detail failure")).mockResolvedValueOnce(detail);
    render(<SaasFactoryPage />);
    fireEvent.click(await screen.findByRole("button", { name: /Video studio project/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Temporary detail failure");
    fireEvent.click(screen.getByRole("button", { name: /Video studio project/ }));
    expect(await screen.findByRole("button", { name: "pipeline.resume" })).toBeVisible();
    expect(apiJSON).toHaveBeenCalledTimes(3);
  });

  it("does not render a security approval panel for a summary lacking checkpoint details", async () => {
    const pending = { ...summary, phase: "PENDING_REVIEW" };
    apiJSON.mockResolvedValueOnce({ projects: [pending] }).mockResolvedValueOnce(pending);
    render(<SaasFactoryPage />);
    fireEvent.click(await screen.findByRole("button", { name: /Video studio project/ }));
    await waitFor(() => expect(screen.getByRole("alert")).toBeVisible());
    expect(screen.queryByRole("button", { name: "review.approve" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Video studio project/ })).toBeEnabled();
  });
  it.each([
    ["missing list", {}],
    ["null response", null],
    ["non-array list", { projects: {} }],
    ["null item", { projects: [null] }],
    ["missing phase", { projects: [{ ...summary, phase: null }] }],
    ["missing idea", { projects: [{ ...summary, idea_text: null }] }],
  ])("recovers from %s with a read-only retry", async (_label, payload) => {
    apiJSON.mockResolvedValueOnce(payload).mockResolvedValueOnce({ projects: [summary] });
    render(<SaasFactoryPage />);
    expect(await screen.findByRole("alert")).toHaveTextContent("history.loadError");
    fireEvent.click(screen.getByRole("button", { name: "history.retry" }));
    expect(await screen.findByRole("button", { name: /Video studio project/ })).toBeVisible();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(apiJSON.mock.calls).toEqual([
      ["/api/saas-factory/projects"], ["/api/saas-factory/projects"],
    ]);
  });

  it("discards stale organization history while loading another organization", async () => {
    let resolveOld!: (value: unknown) => void;
    const old = new Promise(resolve => { resolveOld = resolve; });
    apiJSON.mockReturnValueOnce(old).mockResolvedValueOnce({ projects: [] });
    const { rerender } = render(<SaasFactoryPage />);
    org.currentOrgId = "org-2";
    rerender(<SaasFactoryPage />);
    await waitFor(() => expect(apiJSON).toHaveBeenCalledTimes(2));
    await act(async () => { resolveOld({ projects: [summary] }); });
    expect(screen.queryByRole("button", { name: /Video studio project/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

});
