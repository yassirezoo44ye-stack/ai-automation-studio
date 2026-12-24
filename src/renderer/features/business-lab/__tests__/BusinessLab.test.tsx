/**
 * Business Lab — frontend smoke tests.
 * Tests the page renders and the service mock integration.
 */
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import i18n from "../../../i18n";
import { BusinessLabPage } from "../BusinessLabPage";

const state = vi.hoisted(() => ({ freshProjectEntry: false }));
vi.mock("../../../contexts/app", () => ({ useAppContext: () => state }));

// Mock the service
vi.mock("../services/businessService", () => ({
  businessService: {
    listPlans:      vi.fn().mockResolvedValue([]),
    createPlan:     vi.fn().mockResolvedValue({
      id: "plan-1", title: "Test Plan", idea_raw: "Test idea",
      industry: "Tech", stage: "IDEA", status: "DRAFT",
      readiness_score: null, workflow_run_id: null,
      created_at: "2026-01-01", updated_at: "2026-01-01",
    }),
    getPlan:        vi.fn().mockResolvedValue({
      plan: {
        id: "plan-1", title: "Test Plan", idea_raw: "Test idea",
        industry: "Tech", stage: "IDEA", status: "COMPLETED",
        readiness_score: 72, workflow_run_id: null,
        created_at: "2026-01-01", updated_at: "2026-01-01",
      },
      sections: [
        {
          id: "s1", plan_id: "plan-1", section_key: "intake",
          title: "فكرة العمل", content: "محتوى القسم",
          status: "COMPLETED", agent_name: "idea_intake",
          model_used: null, tokens_used: 100, elapsed_ms: 2000,
          retry_count: 0, error_msg: null, updated_at: "2026-01-01",
        },
      ],
      facts: [
        {
          id: "f1", plan_id: "plan-1", fact_key: "problem_statement",
          value: "عدم وجود حل بسيط", source_type: "USER",
          source_url: null, source_note: null,
          status: "UNVERIFIED", confidence: 0.8,
          section: "intake", created_by: "idea_intake", created_at: "2026-01-01",
        },
      ],
      competitors: [],
      score: {
        overall_score: 72, breakdown: { idea_clarity: 8, market_evidence: 14 },
        evidence_count: 5, assumption_count: 2, missing_count: 1,
        computed_at: "2026-01-01",
      },
    }),
    retrySections:    vi.fn().mockResolvedValue({ message: "ok" }),
    cancelPlan:       vi.fn().mockResolvedValue({ message: "ok" }),
    recomputeScore:   vi.fn().mockResolvedValue({ overall_score: 75 }),
    exportPlan:       vi.fn().mockResolvedValue(undefined),
    deletePlan:       vi.fn().mockResolvedValue(undefined),
    streamStatus:     vi.fn().mockReturnValue(() => {}),
  },
}));

// The smoke tests below assert the Arabic copy, so they run in Arabic.
beforeEach(async () => { await i18n.changeLanguage("ar"); });
afterEach(async () => { await i18n.changeLanguage("en"); });

describe("BusinessLabPage", () => {
  it("shows a retry control instead of a misleading empty state on list failure", async () => {
    const { businessService } = await import("../services/businessService");
    vi.mocked(businessService.listPlans).mockRejectedValueOnce(new Error("تعذر تحميل الخطط"));
    render(<BusinessLabPage />);
    expect(await screen.findByRole("alert")).toHaveTextContent("تعذر تحميل الخطط");
    expect(screen.queryByText("لا توجد خطط بعد.")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "إعادة تحميل الخطط" }));
    await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument());
  });
  beforeEach(() => {
    vi.clearAllMocks();
    state.freshProjectEntry = false;
  });

  it("shows the fresh-entry form without creating a plan and keeps writing when collapsed", async () => {
    const { businessService } = await import("../services/businessService");
    state.freshProjectEntry = true;
    render(<BusinessLabPage />);
    const idea = screen.getByRole("textbox", { name: "وصف فكرة العمل" });
    fireEvent.change(idea, { target: { value: "فكرة لتحسين متابعة الطلبات" } });
    fireEvent.click(screen.getByRole("button", { name: "إخفاء نموذج الخطة" }));
    expect(idea).not.toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "+ خطة جديدة" }));
    expect(idea).toBeVisible();
    expect(idea).toHaveValue("فكرة لتحسين متابعة الطلبات");
    expect(businessService.createPlan).not.toHaveBeenCalled();
    await waitFor(() => expect(businessService.listPlans).toHaveBeenCalledOnce());
  });

  it("renders the empty state", async () => {
    render(<BusinessLabPage />);
    await screen.findByText(/مختبر الأعمال/);
    expect(screen.getByText(/اختر خطة أو أنشئ واحدة جديدة/)).toBeInTheDocument();
  });

  it("shows 'New Plan' button", async () => {
    render(<BusinessLabPage />);
    expect(await screen.findByText(/\+ خطة جديدة/)).toBeInTheDocument();
  });

  it("opens new plan form when clicking the button", async () => {
    render(<BusinessLabPage />);
    const btn = await screen.findByText(/\+ خطة جديدة/);
    fireEvent.click(btn);
    expect(screen.getByText(/خطة عمل جديدة/)).toBeInTheDocument();
    expect(screen.getByText(/ابدأ التحليل/)).toBeInTheDocument();
  });

  it("shows validation error for short idea", async () => {
    render(<BusinessLabPage />);
    fireEvent.click(await screen.findByText(/\+ خطة جديدة/));
    fireEvent.click(screen.getByText(/ابدأ التحليل/));
    await waitFor(() =>
      expect(screen.getByText(/صف فكرتك بجملتين على الأقل/)).toBeInTheDocument()
    );
  });

  it("loads plan list on mount", async () => {
    const { businessService } = await import("../services/businessService");
    render(<BusinessLabPage />);
    await waitFor(() => expect(businessService.listPlans).toHaveBeenCalledOnce());
  });

  it("shows plan detail when a plan is loaded", async () => {
    const { businessService } = await import("../services/businessService");
    // Simulate a plan in the list
    vi.mocked(businessService.listPlans).mockResolvedValue([{
      id: "plan-1", title: "Test Plan", idea_raw: "Test idea",
      industry: "Tech", stage: "IDEA", status: "COMPLETED",
      readiness_score: 72, workflow_run_id: null,
      created_at: "2026-01-01", updated_at: "2026-01-01",
    }]);

    render(<BusinessLabPage />);
    const item = await screen.findByText("Test Plan");
    fireEvent.click(item);

    await waitFor(() => expect(businessService.getPlan).toHaveBeenCalledWith("plan-1"));
    await screen.findByText(/نظرة عامة/);
  });

  it("shows score ring when score is available", async () => {
    const { businessService } = await import("../services/businessService");
    vi.mocked(businessService.listPlans).mockResolvedValue([{
      id: "plan-1", title: "Test Plan", idea_raw: "Test idea",
      industry: null, stage: "IDEA", status: "COMPLETED",
      readiness_score: 72, workflow_run_id: null,
      created_at: "2026-01-01", updated_at: "2026-01-01",
    }]);

    render(<BusinessLabPage />);
    fireEvent.click(await screen.findByText("Test Plan"));

    // After load, score ring should show
    await waitFor(() => expect(screen.getByText("72")).toBeInTheDocument());
  });
});

describe("BusinessLabPage in English", () => {
  beforeEach(async () => {
    vi.clearAllMocks();
    await i18n.changeLanguage("en");
  });

  it("shows English copy, not hard-coded Arabic, when the UI is in English", async () => {
    render(<BusinessLabPage />);
    expect(await screen.findByText(/Business Lab/)).toBeInTheDocument();
    expect(screen.getByText("Pick a plan or create a new one")).toBeInTheDocument();
    fireEvent.click(screen.getByText("+ New plan"));
    expect(screen.getByText(/New business plan/)).toBeInTheDocument();
    fireEvent.click(screen.getByText(/Start analysis/));
    expect(await screen.findByText("Describe your idea in at least two sentences")).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/[\u0600-\u06FF]/);
  });

  it("translates stage names, status badges and score counts", async () => {
    const { businessService } = await import("../services/businessService");
    vi.mocked(businessService.listPlans).mockResolvedValueOnce([{
      id: "plan-1", title: "Test Plan", idea_raw: "Test idea", industry: "Tech", stage: "IDEA",
      status: "COMPLETED", readiness_score: 72, workflow_run_id: null,
      created_at: "2026-01-01", updated_at: "2026-01-01",
    }] as never);
    render(<BusinessLabPage />);
    fireEvent.click(await screen.findByText("Test Plan"));
    expect(await screen.findByText("Readiness score")).toBeInTheDocument();
    expect(screen.getByText("5 evidence · 2 assumptions · 1 missing")).toBeInTheDocument();
    expect(screen.getAllByText("Completed").length).toBeGreaterThan(0);
  });
});
