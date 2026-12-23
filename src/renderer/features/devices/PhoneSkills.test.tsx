import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { peekAssistantHandoff } from "../../shared/utils/assistantHandoff";

const { navigate } = vi.hoisted(() => ({ navigate: vi.fn() }));
vi.mock("../../contexts/app", () => ({ useAppContext: () => ({ setPage: navigate }) }));
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
import { PhoneSkills } from "./PhoneSkills";

describe("Phone Skills", () => {
  beforeEach(() => {
    sessionStorage.clear();
    navigate.mockClear();
    window.history.replaceState(null, "", "/devices#phone-skills");
  });
  afterEach(() => { cleanup(); window.history.replaceState(null, "", "/"); });

  it("opens the PWA shortcut and does not automatically prepare or send a prompt", () => {
    const { container } = render(<PhoneSkills />);
    expect(container.querySelector("details")?.open).toBe(true);
    expect(peekAssistantHandoff()).toBe("");
    expect(navigate).not.toHaveBeenCalled();
  });

  it("hands the selected template and explicit notes to the existing editable assistant", () => {
    render(<PhoneSkills />);
    fireEvent.change(screen.getByLabelText("phoneSkills.choose"), { target: { value: "backup" } });
    fireEvent.change(screen.getByLabelText("phoneSkills.notes"), { target: { value: "Review a backup plan" } });
    fireEvent.click(screen.getByRole("button", { name: "phoneSkills.draft" }));
    expect(peekAssistantHandoff()).toBe("phoneSkills.prompts.backup\n\nReview a backup plan");
    expect(navigate).toHaveBeenCalledTimes(1);
    expect(navigate).toHaveBeenCalledWith("ai");
  });
});
