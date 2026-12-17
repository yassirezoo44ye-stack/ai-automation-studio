import { render, screen, fireEvent } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { NewProjectPage } from "../NewProjectPage";
import { createProject } from "../../app-builder/services/builderService";

const { setPage } = vi.hoisted(() => ({ setPage: vi.fn() }));
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock("../../../contexts/app", () => ({ useAppContext: () => ({ setPage }) }));
vi.mock("../../app-builder/services/builderService", () => ({ createProject: vi.fn() }));

const destinations = [
  ["business", "business-lab"],
  ["application", "app-builder"],
  ["saas", "saas-factory"],
  ["design", "design"],
  ["automation", "automation"],
];

describe("New Project opens workspaces without creating general projects", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
  });

  it("shows the heading, intent, and exactly five choices", () => {
    render(<NewProjectPage />);
    expect(screen.getByRole("heading", { name: "newProject.pageTitle" })).toBeInTheDocument();
    expect(screen.getByText("newProject.subtitle")).toBeInTheDocument();
    const choices = screen.getAllByRole("button", { name: /^newProject\.types\./ });
    expect(choices).toHaveLength(5);
    expect(choices[0]).toHaveAccessibleName("newProject.types.application.title");
    expect(choices[0].querySelector("img")).toHaveAttribute("src", "/flow-tk-mark.svg");
    expect(screen.getByRole("region", { name: "newProject.otherTitle" })).toContainElement(choices[4]);
    expect(screen.getByText("newProject.hint")).toBeVisible();
    expect(createProject).not.toHaveBeenCalled();
  });

  it("previews changes, cancels them, and restores an applied layout after remount", () => {
    const view = render(<NewProjectPage />);
    const choices = () => screen.getAllByRole("button", { name: /^newProject\.types\./ });
    const edit = () => fireEvent.click(screen.getByRole("button", { name: "newProject.layout.edit" }));
    edit();
    fireEvent.change(screen.getAllByRole("combobox")[0], { target: { value: "saas" } });
    expect(choices()[0]).toHaveAccessibleName("newProject.types.saas.title");
    expect(choices()[0]).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "newProject.layout.cancel" }));
    expect(choices()[0]).toHaveAccessibleName("newProject.types.application.title");
    edit();
    fireEvent.change(screen.getAllByRole("combobox")[0], { target: { value: "saas" } });
    fireEvent.change(screen.getAllByRole("combobox")[4], { target: { value: "design" } });
    fireEvent.click(screen.getByRole("checkbox"));
    fireEvent.click(screen.getByRole("button", { name: "newProject.layout.save" }));
    view.unmount();
    render(<NewProjectPage />);
    expect(choices()[0]).toHaveAccessibleName("newProject.types.saas.title");
    expect(screen.getByRole("button", { name: "newProject.types.application.title" }).querySelector("img")).toBeNull();
    expect(choices()[4]).toHaveAccessibleName("newProject.types.design.title");
    fireEvent.click(choices()[0]);
    expect(setPage).toHaveBeenCalledExactlyOnceWith("saas-factory", { freshProject: true });
  });

  it("reads the older first-choice preference and allows previewing the default order", () => {
    localStorage.setItem("flow.new-project.layout.v1", JSON.stringify({ primary: "business", showBrand: false }));
    render(<NewProjectPage />);
    const choices = () => screen.getAllByRole("button", { name: /^newProject\.types\./ });
    expect(choices()[0]).toHaveAccessibleName("newProject.types.business.title");
    fireEvent.click(screen.getByRole("button", { name: "newProject.layout.edit" }));
    fireEvent.click(screen.getByRole("button", { name: "newProject.layout.reset" }));
    expect(choices()[0]).toHaveAccessibleName("newProject.types.application.title");
    fireEvent.click(screen.getByRole("button", { name: "newProject.layout.cancel" }));
    expect(choices()[0]).toHaveAccessibleName("newProject.types.business.title");
  });

  it.each(["SaaS first, design last, hide logo", "ساس أولاً، التصميم أخيراً، أخف الشعار"])(
    "validates and previews a layout command without saving until approved: %s",
    (command) => {
      render(<NewProjectPage />);
      const choices = () => screen.getAllByRole("button", { name: /^newProject\.types\./ });
      fireEvent.click(screen.getByRole("button", { name: "newProject.layout.edit" }));
      const field = screen.getByRole("textbox", { name: "newProject.layout.command" });
      const preview = screen.getByRole("button", { name: "newProject.layout.previewCommand" });
      fireEvent.change(field, { target: { value: "design first, unknown last" } });
      fireEvent.click(preview);
      expect(screen.getByRole("alert")).toHaveTextContent("newProject.layout.commandError");
      expect(choices()[0]).toHaveAccessibleName("newProject.types.application.title");
      fireEvent.change(field, { target: { value: command } });
      fireEvent.click(preview);
      expect(choices()[0]).toHaveAccessibleName("newProject.types.saas.title");
      expect(choices()[4]).toHaveAccessibleName("newProject.types.design.title");
      expect(screen.getByRole("checkbox")).not.toBeChecked();
      expect(localStorage.getItem("flow.new-project.layout.v1")).toBeNull();
      expect(setPage).not.toHaveBeenCalled();
      fireEvent.click(screen.getByRole("button", { name: "newProject.layout.save" }));
      expect(JSON.parse(localStorage.getItem("flow.new-project.layout.v1") ?? "{}")).toMatchObject({
        order: ["saas", "application", "automation", "business", "design"],
        showBrand: false,
      });
    },
  );

  it("restores the previous order and logo after approval and persists the undo", () => {
    const view = render(<NewProjectPage />);
    const choices = () => screen.getAllByRole("button", { name: /^newProject\.types\./ });
    const button = (key: string) => screen.getByRole("button", { name: `newProject.layout.${key}` });
    fireEvent.click(button("edit"));
    fireEvent.change(screen.getAllByRole("combobox")[0], { target: { value: "design" } });
    fireEvent.click(screen.getByRole("checkbox"));
    fireEvent.click(button("save"));
    expect(choices()[0]).toHaveAccessibleName("newProject.types.design.title");
    expect(screen.getByRole("status")).toHaveTextContent("newProject.layout.saved");

    fireEvent.click(button("edit"));
    fireEvent.click(button("save"));
    fireEvent.click(button("undo"));
    expect(screen.getByRole("status")).toHaveTextContent("newProject.layout.restored");
    expect(screen.queryByRole("button", { name: "newProject.layout.undo" })).not.toBeInTheDocument();

    view.unmount();
    render(<NewProjectPage />);
    expect(choices()[0]).toHaveAccessibleName("newProject.types.application.title");
    expect(choices()[0].querySelector("img")).toHaveAttribute("src", "/flow-tk-mark.svg");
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
