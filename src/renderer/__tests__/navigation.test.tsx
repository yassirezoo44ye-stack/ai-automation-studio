/**
 * Navigation regression tests.
 *
 * Root cause being guarded against: AppLayout's page switch used a plain
 * synchronous setState. When the target page's lazy chunk hadn't loaded
 * yet, the render attempting to mount it could suspend mid-commit, which
 * left AnimatePresence's children-tracking out of sync with React's actual
 * committed tree — Sidebar (a sibling, unaffected by the suspension) would
 * show the new page as active while <main> kept rendering the previous
 * page's content. Fixed by routing page switches through useTransition
 * (AppContext.tsx) and giving ErrorBoundary a `key={page}` (AppLayout.tsx)
 * so an error on one page can never leak into the next page's view.
 *
 * These tests render the real AppProvider + AppLayout + Sidebar + the real
 * PageTransition/ErrorBoundary/Suspense wiring — only the feature pages
 * and the auth/org contexts are stubbed, since their own data-fetching is
 * not what's under test here.
 *
 * NOTE: Sidebar labels reflect the consolidated nav (target structure):
 *   Main:     Home, My AI Assistant, Flow Feed
 *   Create:   New Project
 *   Run:      Leads, Automate, Devices
 *   Discover: Discover
 *   System:   Teams, Billing, Settings
 *
 * All other pages (app-builder, design, saas-factory, business-lab, and all
 * admin/platform pages) are intentionally hidden from the sidebar; they
 * remain in the app and are still reachable via direct URL or command palette.
 */
import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import { describe, it, expect, vi, afterEach } from "vitest";
import { AppProvider } from "../contexts/AppContext";
import { AppLayout } from "../components/layout/AppLayout";

vi.mock("../contexts/AuthContext", () => ({
  useAuth: () => ({ user: { email: "qa@example.com" }, logout: vi.fn() }),
}));
let currentOrg: { id: string; name: string } | null = null;
vi.mock("../contexts/OrgContext", () => ({
  useOrg: () => ({ orgs: currentOrg ? [currentOrg] : [], currentOrgId: currentOrg?.id ?? null, currentOrg, loading: false, setCurrentOrgId: vi.fn(), refreshOrgs: vi.fn(), createOrg: vi.fn() }),
}));

// Toggled per-test to exercise the ErrorBoundary-reset regression guard.
let newProjectShouldThrow = false;

// ── Workspace ──
vi.mock("../features/home", () => ({ HomePage: () => <div>HOME_PAGE_CONTENT</div> }));
vi.mock("../features/app-builder", () => ({ AppBuilderPage: () => <div>APP_BUILDER_PAGE_CONTENT</div> }));
vi.mock("../features/marketplace", () => ({ MarketplacePage: () => <div>MARKETPLACE_PAGE_CONTENT</div> }));

// ── Create / Build ──
vi.mock("../features/new-project/NewProjectPage", () => ({
  NewProjectPage: () => {
    if (newProjectShouldThrow) throw new Error("Simulated new-project crash");
    return <div>NEW_PROJECT_PAGE_CONTENT</div>;
  },
}));
vi.mock("../features/design-studio", () => ({ DesignStudio: () => <div>DESIGN_PAGE_CONTENT</div> }));
vi.mock("../features/saas-factory", () => ({ SaasFactoryPage: () => <div>SAAS_FACTORY_PAGE_CONTENT</div> }));
vi.mock("../features/business-lab", () => ({ BusinessLabPage: () => <div>BUSINESS_LAB_PAGE_CONTENT</div> }));

// ── Run ──
vi.mock("../features/leads", () => ({ LeadsPage: () => <div>LEADS_PAGE_CONTENT</div> }));
vi.mock("../features/devices", () => ({ DevicesPage: () => <div>DEVICES_PAGE_CONTENT</div> }));
vi.mock("../features/agentos", () => ({ AgentOSPage: () => <div>AGENTOS_PAGE_CONTENT</div> }));
vi.mock("../features/automation/AutomationPage", () => ({ AutomationPage: () => <div>AUTOMATION_PAGE_CONTENT</div> }));
vi.mock("../features/runs", () => ({ RunsPage: () => <div>RUNS_PAGE_CONTENT</div> }));
vi.mock("../features/integrations", () => ({ IntegrationsPage: () => <div>INTEGRATIONS_PAGE_CONTENT</div> }));

// ── Discover / Feed ──
vi.mock("../features/discover", () => ({ DiscoverPage: () => <div>DISCOVER_PAGE_CONTENT</div> }));
vi.mock("../features/feed", () => ({ FeedPage: () => <div>FEED_PAGE_CONTENT</div> }));
vi.mock("../features/careers/CareersPage", () => ({ CareersPage: () => <div>CAREERS_PAGE_CONTENT</div> }));
vi.mock("../features/study-library/StudyLibraryPage", () => ({ StudyLibraryPage: () => <div>STUDY_PAGE_CONTENT</div> }));

// ── Platform ──
vi.mock("../features/observability", () => ({ ObservabilityPage: () => <div>OBSERVABILITY_PAGE_CONTENT</div> }));
vi.mock("../features/ai-routing", () => ({ AIRoutingPage: () => <div>AI_ROUTING_PAGE_CONTENT</div> }));
vi.mock("../features/plugins", () => ({ PluginsPage: () => <div>PLUGINS_PAGE_CONTENT</div> }));
vi.mock("../features/sandbox", () => ({ SandboxPage: () => <div>SANDBOX_PAGE_CONTENT</div> }));
vi.mock("../features/training-studio", () => ({ TrainingStudioPage: () => <div>TRAINING_STUDIO_PAGE_CONTENT</div> }));

// ── System ──
vi.mock("../features/organizations", () => ({ OrganizationsPage: () => <div>ORGANIZATIONS_PAGE_CONTENT</div> }));
vi.mock("../features/settings", () => ({ SettingsPage: () => <div>SETTINGS_PAGE_CONTENT</div> }));
vi.mock("../features/teams", () => ({ TeamsPage: () => <div>TEAMS_PAGE_CONTENT</div> }));
vi.mock("../features/billing", () => ({ BillingPage: () => <div>BILLING_PAGE_CONTENT</div> }));

// Unused pages (still in app, just not in sidebar nav)
vi.mock("../features/ai", () => ({ AIWorkspace: () => <div>AI_PAGE_CONTENT</div> }));
vi.mock("../features/dev", () => ({ DevWorkspace: () => <div>DEV_PAGE_CONTENT</div> }));
vi.mock("../features/social", () => ({ SocialPage: () => <div>SOCIAL_PAGE_CONTENT</div> }));

function renderApp() {
  return render(
    <AppProvider>
      <AppLayout />
    </AppProvider>,
  );
}

describe("navigation", () => {
  beforeEach(() => {
    // Reset URL so parseCurrentPath() starts each test at home ("/home").
    window.history.replaceState(null, "", "/home");
  });

  afterEach(() => {
    newProjectShouldThrow = false;
    currentOrg = null;
  });

  it("lands on Home, not the app builder, after signing in on /login or /register", async () => {
    window.history.replaceState(null, "", "/login");
    renderApp();
    await waitFor(() => expect(window.location.pathname).toBe("/home"));
  });

  it.each([
    ["/home", "HOME"], ["/ai", "AI"], ["/dev", "DEV"], ["/design", "DESIGN"],
    ["/automation", "AUTOMATION"], ["/social", "SOCIAL"], ["/settings", "SETTINGS"],
    ["/agentos", "AGENTOS"], ["/marketplace", "MARKETPLACE"], ["/organizations", "ORGANIZATIONS"],
    ["/teams", "TEAMS"], ["/billing", "BILLING"], ["/plugins", "PLUGINS"], ["/sandbox", "SANDBOX"],
    ["/ai-routing", "AI_ROUTING"], ["/observability", "OBSERVABILITY"], ["/app-builder", "APP_BUILDER"],
    ["/runs", "RUNS"], ["/integrations", "INTEGRATIONS"], ["/training", "TRAINING_STUDIO"],
    ["/business-lab", "BUSINESS_LAB"], ["/devices", "DEVICES"], ["/discover", "DISCOVER"],
    ["/feed", "FEED"], ["/careers", "CAREERS"], ["/study-library", "STUDY"], ["/leads", "LEADS"],
    ["/saas-factory", "SAAS_FACTORY"], ["/new-project", "NEW_PROJECT"],
  ])("opens the correct page for direct route %s", async (path, content) => {
    window.history.replaceState(null, "", path); renderApp();
    await screen.findByText(`${content}_PAGE_CONTENT`, {}, { timeout: 8000 });
    expect(window.location.pathname).toBe(path);
  });

  /**
   * All sidebar nav buttons — title attribute matches the i18n label.
   * Label → page content invariant: the content shown must always match
   * the button that's marked aria-current="page".
   */
  it("keeps daily navigation visible and reveals specialist destinations on demand", async () => {
    renderApp();
    await screen.findByText("HOME_PAGE_CONTENT");
    expect(screen.getByRole("button", { name: "New Project" })).toBeVisible();
    expect(screen.getByTitle("Flow Feed").closest("details")).not.toHaveAttribute("open");
    const more = screen.getByTitle("More");
    fireEvent.click(more);
    expect(screen.getByRole("button", { name: "Flow Feed" })).toBeVisible();
    fireEvent.click(screen.getByTitle("Flow Feed"));
    await screen.findByText("FEED_PAGE_CONTENT");
    expect(screen.getByTitle("Flow Feed").closest("details")).toHaveAttribute("open");
  });

  it("clicking each sidebar item renders that page and marks it active — never disagreeing", async () => {
    renderApp();
    await screen.findByText("HOME_PAGE_CONTENT", {}, { timeout: 8000 });

    // Four sections, then the specialist pages under More.
    const cases: [string, string][] = [
      ["Automate", "AUTOMATION_PAGE_CONTENT"],
      ["Customers", "LEADS_PAGE_CONTENT"],
      ["Settings", "SETTINGS_PAGE_CONTENT"],
      ["Flow Feed", "FEED_PAGE_CONTENT"],
      ["Career Assistant", "CAREERS_PAGE_CONTENT"],
      ["Discover", "DISCOVER_PAGE_CONTENT"],
      ["Visual Study Library", "STUDY_PAGE_CONTENT"],
      ["Home", "HOME_PAGE_CONTENT"],
    ];

    for (const [label, expectedContent] of cases) {
      const navButton = screen.getByTitle(label);
      const disclosure = navButton.closest("details");
      if (disclosure && !disclosure.open) fireEvent.click(disclosure.querySelector("summary")!);
      fireEvent.click(navButton);
      await waitFor(() => expect(screen.getByText(expectedContent)).toBeInTheDocument(), { timeout: 8000 });
      expect(screen.getByTitle(label)).toHaveAttribute("aria-current", "page");
    }
  }, 60000);

  it("reaches every page of a section from its tabs and keeps the section active", async () => {
    renderApp();
    await screen.findByText("HOME_PAGE_CONTENT", {}, { timeout: 8000 });
    fireEvent.click(screen.getByTitle("Settings"));
    await screen.findByText("SETTINGS_PAGE_CONTENT", {}, { timeout: 8000 });

    const tabs = screen.getByRole("navigation", { name: "Settings" });
    for (const [label, content] of [["Teams", "TEAMS"], ["Billing", "BILLING"], ["Devices", "DEVICES"], ["Integrations", "INTEGRATIONS"]]) {
      fireEvent.click(within(tabs).getByRole("button", { name: label }));
      await screen.findByText(`${content}_PAGE_CONTENT`, {}, { timeout: 8000 });
      expect(within(tabs).getByRole("button", { name: label })).toHaveAttribute("aria-current", "page");
      expect(screen.getByTitle("Settings")).toHaveAttribute("aria-current", "page");
    }
  }, 60000);

  it("keeps organization and account details out of the shared heading without losing workspace context", async () => {
    currentOrg = { id: "workspace", name: "gt" };
    window.history.replaceState(null, "", "/new-project");
    renderApp();
    await screen.findByText("NEW_PROJECT_PAGE_CONTENT");
    const header = document.querySelector<HTMLElement>(".flow-topbar")!;
    expect(within(header).queryByText("gt")).not.toBeInTheDocument();
    expect(within(header).queryByLabelText("qa@example.com")).not.toBeInTheDocument();
    expect(screen.getByTitle("gt").closest("aside")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sign Out" })).toBeInTheDocument();
    expect(screen.getAllByRole("navigation", { name: "Main navigation" })).toHaveLength(1);
  });

  it("deduplicates the shell landmark and exposes drawer close and keyboard navigation", async () => {
    renderApp();
    await screen.findByText("HOME_PAGE_CONTENT");
    const open = screen.getByRole("button", { name: "Open navigation menu" });
    fireEvent.click(open);
    expect(open).toHaveAttribute("aria-expanded", "true");
    expect(open).toHaveAttribute("aria-controls", "workspace-sidebar");
    fireEvent.click(screen.getByRole("button", { name: "Close navigation menu" }));
    expect(open).toHaveAttribute("aria-expanded", "false");

    fireEvent.click(open);
    fireEvent.click(screen.getByTitle("Customers"));
    await screen.findByText("LEADS_PAGE_CONTENT");
    expect(open).toHaveAttribute("aria-expanded", "false");
  });

  it("survives rapid sequential navigation without ending up on the wrong page", async () => {
    renderApp();
    await screen.findByText("HOME_PAGE_CONTENT", {}, { timeout: 8000 });

    // Fire clicks back-to-back with no awaits in between — the scenario
    // that used to desync Sidebar from <main>.
    fireEvent.click(screen.getByTitle("Automate"));
    fireEvent.click(screen.getByTitle("Customers"));
    fireEvent.click(screen.getByTitle("Settings"));

    await waitFor(() => expect(screen.getByText("SETTINGS_PAGE_CONTENT")).toBeInTheDocument(), { timeout: 8000 });
    expect(screen.getByTitle("Settings")).toHaveAttribute("aria-current", "page");
    // No other page's content should be left mounted alongside it.
    expect(screen.queryByText("AUTOMATION_PAGE_CONTENT")).not.toBeInTheDocument();
    expect(screen.queryByText("LEADS_PAGE_CONTENT")).not.toBeInTheDocument();
  }, 60000);

  it("resets ErrorBoundary when navigating away from a page that crashed", async () => {
    newProjectShouldThrow = true;
    renderApp();
    await screen.findByText("HOME_PAGE_CONTENT", {}, { timeout: 8000 });

    fireEvent.click(screen.getByRole("button", { name: "New Project" }));
    await waitFor(() => expect(screen.getByText(/Error in new-project/i)).toBeInTheDocument(), { timeout: 8000 });

    // The crash must not leak into the next page's view.
    fireEvent.click(screen.getByTitle("Home"));
    await waitFor(() => expect(screen.getByText("HOME_PAGE_CONTENT")).toBeInTheDocument(), { timeout: 8000 });
    expect(screen.queryByText(/Error in new-project/i)).not.toBeInTheDocument();
  }, 60000);
});
