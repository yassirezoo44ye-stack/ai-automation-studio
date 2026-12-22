import { render, screen } from "@testing-library/react";
import { describe, it, expect, vi } from "vitest";

let language = "en";
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (k: string) => k, i18n: { language } }) }));

import { LegalPage } from "../LegalPage";
import { legalDocForPath, legalText } from "../legalContent";

describe("legal pages", () => {
  it("routes only /privacy and /terms", () => {
    expect(legalDocForPath("/privacy")).toBe("privacy");
    expect(legalDocForPath("/terms/")).toBe("terms");
    expect(legalDocForPath("/settings")).toBeNull();
  });

  it("renders the privacy policy with every section and a link to the terms", () => {
    language = "en";
    render(<LegalPage doc="privacy" />);
    expect(screen.getByRole("heading", { level: 1, name: "Privacy policy" })).toBeInTheDocument();
    for (const section of legalText("privacy", "en").sections) {
      expect(screen.getByRole("heading", { level: 2, name: section.heading })).toBeInTheDocument();
    }
    expect(screen.getByRole("link", { name: "Terms of use" })).toHaveAttribute("href", "/terms");
  });

  it("renders Arabic right-to-left", () => {
    language = "ar";
    const { container } = render(<LegalPage doc="terms" />);
    expect(screen.getByRole("heading", { level: 1, name: "شروط الاستخدام" })).toBeInTheDocument();
    expect(container.querySelector("main")).toHaveAttribute("dir", "rtl");
  });

  it("keeps both languages in step", () => {
    for (const doc of ["privacy", "terms"] as const) {
      expect(legalText(doc, "ar").sections).toHaveLength(legalText(doc, "en").sections.length);
    }
  });
});
