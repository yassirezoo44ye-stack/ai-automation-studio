import { render, screen, fireEvent } from "@testing-library/react";
import { describe, it, expect, vi } from "vitest";
import React from "react";
import { Sidebar } from "../../../components/layout/Sidebar";

// ── Module mocks ──────────────────────────────────────────────────────────────

const mockSetPage = vi.fn();

vi.mock("../../../contexts/app", () => ({
  useAppContext: vi.fn(() => ({
    page: "leads",
    setPage: mockSetPage,
    sidebarCollapsed: false,
    setSidebarCollapsed: vi.fn(),
  })),
}));

vi.mock("../../../contexts/AuthContext", () => ({
  useAuth: vi.fn(() => ({ user: { email: "test@example.com" }, logout: vi.fn() })),
}));

vi.mock("../../../contexts/OrgContext", () => ({
  useOrg: vi.fn(() => ({ orgs: [], currentOrgId: null, setCurrentOrgId: vi.fn() })),
}));

vi.mock("../../../contexts/lang", () => ({
  useLangContext: vi.fn(() => ({ lang: "en", toggleLang: vi.fn() })),
}));

// ── Tests ─────────────────────────────────────────────────────────────────────

describe("Sidebar — navigation routes", () => {
  it("opens the career assistant from the sidebar", () => {
    render(<Sidebar />);
    fireEvent.click(screen.getByTitle("Career Assistant"));
    expect(mockSetPage).toHaveBeenCalledWith("careers");
  });
  it("renders Settings nav item", () => {
    render(<Sidebar />);
    expect(screen.getByTitle("Settings")).toBeInTheDocument();
  });

  it("opens leads from the Customers section", () => {
    render(<Sidebar />);
    fireEvent.click(screen.getByTitle("Customers"));
    expect(mockSetPage).toHaveBeenCalledWith("leads");
  });

  it("marks the section of the current page as active", () => {
    render(<Sidebar />);
    expect(screen.getByTitle("Customers")).toHaveAttribute("aria-current", "page");
    expect(screen.getByTitle("Settings")).not.toHaveAttribute("aria-current");
  });

  it("existing settings navigation still works", () => {
    render(<Sidebar />);
    fireEvent.click(screen.getByTitle("Settings"));
    expect(mockSetPage).toHaveBeenCalledWith("settings");
  });
});

describe("navigation sections", () => {
  it("keeps every page reachable: a section, More, or the admin list — each page in exactly one", async () => {
    const { NAV_SECTIONS, MORE_PAGES, ADMIN_PAGES } = await import("../../../app/navSections");
    const { PATH_TO_PAGE } = await import("../../../app/routes");
    const placed = [
      ...NAV_SECTIONS.flatMap(s => s.pages.map(p => p.id)),
      ...MORE_PAGES.map(p => p.id),
      ...ADMIN_PAGES,
    ];
    expect(new Set(placed).size).toBe(placed.length);
    expect(new Set(placed)).toEqual(new Set(Object.values(PATH_TO_PAGE)));
    expect(NAV_SECTIONS.find(s => s.id === "settings")?.pages.map(p => p.id)).toEqual(
      expect.arrayContaining(["teams", "billing", "integrations", "devices"]),
    );
  });
});
