import { beforeEach, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { SettingsPage } from "./SettingsPage";
import { apiFetch } from "../../utils/api";
import type * as ApiModule from "../../utils/api";
import i18n from "../../i18n";

vi.mock("../../contexts/app", () => ({
  useAppContext: () => ({ theme: "dark", setTheme: vi.fn(), setSidebarCollapsed: vi.fn() }),
}));
vi.mock("../../contexts/lang", () => ({
  useLangContext: () => ({ lang: "en", setLang: vi.fn() }),
}));
vi.mock("../../contexts/OrgContext", () => ({
  useOrg: () => ({ currentOrgId: null }),
}));
vi.mock("../../utils/api", async original => ({ ...await original<typeof ApiModule>(), apiFetch: vi.fn() }));

function responseFor(path: string, failOptionalSections = false) {
  if (path === "/api/health/full") {
    return Response.json({ status: "ok", checks: { database: "connected", pg_version: "PostgreSQL 18" } });
  }
  if (path === "/api/stats") {
    return failOptionalSections
      ? Response.json({ detail: "Unavailable" }, { status: 503 })
      : Response.json({ projects: 2, conversations: 3, messages: 4, agent_runs: 5, success_rate: 80 });
  }
  if (path === "/api/runtimes") {
    return failOptionalSections
      ? Response.json({ detail: "Unavailable" }, { status: 503 })
      : Response.json({ runtimes: { node: { available: true, version: "24" } } });
  }
  return Response.json({});
}

beforeEach(async () => {
  vi.resetAllMocks();
  await i18n.changeLanguage("en");
  vi.mocked(apiFetch).mockImplementation(async path => responseFor(String(path)));
});

it("shows system usage and runtime load failures and recovers on refresh", async () => {
  vi.mocked(apiFetch).mockImplementation(async path => responseFor(String(path), true));
  render(<SettingsPage />);
  fireEvent.click(screen.getByRole("button", { name: "System" }));

  expect(await screen.findByText(/Could not load runtime information/)).toBeInTheDocument();
  expect(screen.getByText(/Could not load usage statistics/)).toBeInTheDocument();
  expect(screen.getAllByRole("alert")).toHaveLength(2);

  vi.mocked(apiFetch).mockImplementation(async path => responseFor(String(path)));
  fireEvent.click(screen.getAllByRole("button", { name: "Refresh" })[0]);

  await waitFor(() => expect(screen.queryAllByRole("alert")).toHaveLength(0));
  fireEvent.click(screen.getByText("Summary"));
  expect(screen.getByText("Usage")).toBeInTheDocument();
  expect(screen.getByText("node")).toBeInTheDocument();
});
