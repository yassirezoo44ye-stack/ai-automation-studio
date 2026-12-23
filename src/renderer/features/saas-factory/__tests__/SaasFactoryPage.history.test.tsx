import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { apiJSON } = vi.hoisted(() => ({ apiJSON: vi.fn() }));
vi.mock("../../../shared/utils/api", () => ({ apiJSON }));
vi.mock("../../../contexts/OrgContext", () => ({
  useOrg: () => ({ loading: false, currentOrgId: "org-1" }),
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
  beforeEach(() => { apiJSON.mockReset(); });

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
});
