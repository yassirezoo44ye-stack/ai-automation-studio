import { render, screen, fireEvent } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { NewProjectPage } from "../NewProjectPage";
import { createProject } from "../../app-builder/services/builderService";

const { setPage } = vi.hoisted(() => ({ setPage: vi.fn() }));
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock("../../../contexts/app", () => ({ useAppContext: () => ({ setPage }) }));
vi.mock("../../../icons", () => ({
  Icons: new Proxy({} as Record<string, () => null>, { get: () => () => null }),
}));
vi.mock("../../app-builder/services/builderService", () => ({ createProject: vi.fn() }));

const destinations = [
  ["business", "business-lab"],
  ["application", "app-builder"],
  ["saas", "saas-factory"],
  ["design", "design"],
  ["automation", "automation"],
];

describe("New Project opens workspaces without creating general projects", () => {
  beforeEach(() => vi.clearAllMocks());

  it("shows the heading, intent, and exactly five choices", () => {
    render(<NewProjectPage />);
    expect(screen.getByRole("heading", { name: "newProject.pageTitle" })).toBeInTheDocument();
    expect(screen.getByText("newProject.subtitle")).toBeInTheDocument();
    const choices = screen.getAllByRole("button");
    expect(choices).toHaveLength(5);
    expect(choices[0]).toHaveAccessibleName("newProject.types.application.title");
    expect(screen.getByRole("region", { name: "newProject.otherTitle" })).toContainElement(choices[4]);
    expect(screen.getByText("newProject.hint")).toBeVisible();
    expect(createProject).not.toHaveBeenCalled();
  });

  it.each(destinations)("%s opens %s without a project write", (type, page) => {
    render(<NewProjectPage />);
    const card = screen.getByRole("button", { name: `newProject.types.${type}.title` });
    expect(card).toHaveAccessibleDescription(`newProject.types.${type}.desc newProject.types.${type}.action`);
    fireEvent.click(card);
    expect(setPage).toHaveBeenCalledExactlyOnceWith(page, { freshProject: true });
    expect(createProject).not.toHaveBeenCalled();
  });
});
