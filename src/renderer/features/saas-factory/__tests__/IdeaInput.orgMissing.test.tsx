import { render, screen, fireEvent } from "@testing-library/react";
import { describe, it, expect, vi } from "vitest";
import { IdeaInput } from "../components/IdeaInput";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string, fallback?: string) => fallback ?? k, i18n: { language: "en" } }),
}));

describe("IdeaInput organization hint", () => {
  it("shows how to get an organization instead of a loading hint when none exists", () => {
    const go = vi.fn();
    render(<IdeaInput onSubmit={vi.fn()} loading={false} orgReady={false} orgMissing onGoToOrganizations={go} />);
    expect(screen.queryByText("Loading organization…")).toBeNull();
    expect(screen.getByText(/Pick or create an organization/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Go to Organizations" }));
    expect(go).toHaveBeenCalledOnce();
  });

  it("still shows the loading hint while organizations are loading", () => {
    render(<IdeaInput onSubmit={vi.fn()} loading={false} orgReady={false} />);
    expect(screen.getByText("Loading organization…")).toBeInTheDocument();
  });
});
