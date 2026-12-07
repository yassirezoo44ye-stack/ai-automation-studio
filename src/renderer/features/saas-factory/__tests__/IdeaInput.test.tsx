import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { IdeaInput } from "../components/IdeaInput";

vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

describe("SaaS new project entry", () => {
  it("shows what the explicit action starts and requires valid organization and idea", () => {
    const submit = vi.fn();
    const { rerender } = render(<IdeaInput onSubmit={submit} loading={false} orgReady={false} fresh />);
    const input = screen.getByRole("textbox", { name: "input.ariaLabel" });
    expect(input).toHaveAccessibleDescription("input.nextStep");
    const action = screen.getByRole("button", { name: "input.startPipeline" });
    fireEvent.change(input, { target: { value: "  Simple sales workspace  " } });
    expect(action).toBeDisabled();
    fireEvent.submit(input.closest("form")!);
    expect(submit).not.toHaveBeenCalled();
    rerender(<IdeaInput onSubmit={submit} loading={false} orgReady fresh />);
    expect(action).toBeEnabled();
    fireEvent.click(action);
    expect(submit).toHaveBeenCalledExactlyOnceWith("Simple sales workspace");
  });

  it("keeps the idea if the submission completes without switching to a project", () => {
    const submit = vi.fn();
    const { rerender } = render(<IdeaInput onSubmit={submit} loading={false} orgReady fresh />);
    const input = screen.getByRole("textbox", { name: "input.ariaLabel" });
    fireEvent.change(input, { target: { value: "A portal for shops" } });
    rerender(<IdeaInput onSubmit={submit} loading orgReady fresh />);
    fireEvent.submit(input.closest("form")!);
    expect(submit).not.toHaveBeenCalled();
    rerender(<IdeaInput onSubmit={submit} loading={false} orgReady fresh />);
    expect(input).toHaveValue("A portal for shops");
    expect(screen.getByRole("button", { name: "input.startPipeline" })).toBeEnabled();
  });
});
