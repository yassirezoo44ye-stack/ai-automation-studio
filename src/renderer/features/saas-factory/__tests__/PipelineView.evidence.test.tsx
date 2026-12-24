import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { PipelineView } from "../components/PipelineView";
import type { FactoryProject } from "../types/saasFactory.types";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

const common = {
  id: "project", idea_text: "Fixture", app_builder_app_id: "app", flow_creation_id: "creation",
  started_at: "2026-12-22T00:00:00Z", updated_at: "2026-12-22T00:00:00Z",
  completed_at: null, error_message: null,
};
const checkpoint = {
  IDEA: {}, BLUEPRINT: {}, BUILDING: { build_status: "ready" },
  TESTING: { coverage_pct: 100, overall: "pass", executed: false },
  VERIFYING: { findings: [], overall: "pass", rls_covered: true, executed: false },
  DEPLOYING: { creation_id: "creation" }, LIVE: { creation_id: "creation" },
};
function view(overrides: Partial<FactoryProject> = {}) {
  return render(<PipelineView project={{ ...common, phase: "LIVE", checkpoint, ...overrides }}
    onResume={vi.fn()} onDelete={vi.fn()} onApprove={vi.fn()} onReject={vi.fn()} />);
}
function card(label: string) {
  return screen.getByText(label).closest(".sf-phase-card");
}

describe("SaaS evidence labels", () => {
  it("disables project deletion while the pipeline is running", () => {
    view({ phase: "BUILDING" });
    expect(screen.getByRole("button", { name: "pipeline.delete" })).toBeDisabled();
    expect(screen.getByText("pipeline.deleteWhileRunning")).toBeVisible();
  });
  it("does not display a saved badge before completion is persisted", () => {
    view({ completed_at: null });
    expect(screen.queryByText(/pipeline\.live/)).not.toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("pipeline.saveUnconfirmed");
    expect(card("phases.LIVE.label")).not.toHaveClass("sf-phase-card--done");
  });

  it("labels completed static analyses as reviews rather than successful runtime tests", () => {
    view({ completed_at: common.updated_at });
    expect(card("phases.TESTING.label")).toHaveClass("sf-phase-card--reviewed");
    expect(card("phases.VERIFYING.label")).toHaveClass("sf-phase-card--reviewed");
    expect(screen.queryByText("coverage_pct")).not.toBeInTheDocument();
    expect(screen.getByText(/pipeline\.live/)).toBeVisible();
    expect(screen.getByText("pipeline.runtimeUnverified")).toBeVisible();
  });

  it("marks a failed partial build as failed even when checkpoint exists", () => {
    view({ phase: "FAILED", error_message: "partial build",
      checkpoint: { ...checkpoint, BUILDING: { build_status: "partial" } } });
    expect(card("phases.BUILDING.label")).toHaveClass("sf-phase-card--failed");
    expect(card("phases.TESTING.label")).toHaveClass("sf-phase-card--pending");
    expect(screen.getByRole("button", { name: "pipeline.resume" })).toBeEnabled();
  });

  it("does not claim a saved app when the persisted creation ID does not match", () => {
    view({ completed_at: common.updated_at, flow_creation_id: "other" });
    expect(screen.queryByText(/pipeline\.live/)).not.toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("pipeline.saveUnconfirmed");
  });

  it("does not expose approval or crash for malformed security findings", () => {
    view({ phase: "PENDING_REVIEW", checkpoint: {
      ...checkpoint, VERIFYING: { overall: "warn", findings: { malformed: true }, rls_covered: true },
    } });
    expect(screen.getByRole("alert")).toHaveTextContent("review.incomplete");
    expect(screen.getByRole("button", { name: "review.approve" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "review.reject" })).toBeEnabled();
  });

  it("blocks approval when a supposedly warn report contains a critical finding", () => {
    view({ phase: "PENDING_REVIEW", checkpoint: {
      ...checkpoint, VERIFYING: { overall: "warn", findings: [
        { severity: "critical", area: "auth", note: "broken" },
      ], rls_covered: true },
    } });
    expect(screen.getByRole("button", { name: "review.approve" })).toBeDisabled();
    expect(screen.getByText("broken")).toBeVisible();
  });

  it("keeps legitimate noncritical review approvals available", () => {
    view({ phase: "PENDING_REVIEW", checkpoint: {
      ...checkpoint, VERIFYING: { overall: "warn", findings: [
        { severity: "warn", area: "auth", note: "review needed" },
      ], rls_covered: false },
    } });
    expect(screen.getByRole("button", { name: "review.approve" })).toBeEnabled();
  });

});
