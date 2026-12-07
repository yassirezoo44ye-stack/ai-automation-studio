import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { BarrelButton } from "../BarrelButton";
import { GoldButton } from "../gold";

const motionPreference = (reduce: boolean) => {
  vi.stubGlobal("matchMedia", vi.fn(() => ({ matches: reduce, addEventListener: vi.fn(), addListener: vi.fn() })));
};

afterEach(() => vi.unstubAllGlobals());

describe("barrel actions", () => {
  it("leaves the emoji out of the name, rolls only the label and runs each click immediately", () => {
    motionPreference(false);
    const onClick = vi.fn();
    const cancel = vi.fn();
    render(<BarrelButton emoji="💬" onClick={onClick}>اسأل</BarrelButton>);
    const button = screen.getByRole("button", { name: /^اسأل$/ });
    const label = screen.getByText("اسأل");
    const animate = vi.fn(() => ({ cancel }));
    Object.assign(label, { animate });
    expect(screen.getByText("💬")).toHaveAttribute("aria-hidden", "true");
    fireEvent.click(button);
    expect(animate).toHaveBeenCalledOnce();
    expect(onClick).toHaveBeenCalledOnce();
    fireEvent.click(button);
    expect(cancel).toHaveBeenCalledOnce();
    expect(onClick).toHaveBeenCalledTimes(2);
  });

  it("does not animate with reduced motion but still performs the action", () => {
    motionPreference(true);
    const onClick = vi.fn();
    render(<BarrelButton onClick={onClick}>Open</BarrelButton>);
    const animate = vi.fn();
    Object.assign(screen.getByText("Open"), { animate });
    fireEvent.click(screen.getByRole("button", { name: "Open" }));
    expect(onClick).toHaveBeenCalledOnce();
    expect(animate).not.toHaveBeenCalled();
  });

  it("keeps native submit and disabled semantics", () => {
    motionPreference(false);
    const submit = vi.fn(event => event.preventDefault());
    const { rerender } = render(<form onSubmit={submit}><GoldButton type="submit">Save</GoldButton></form>);
    screen.getByRole("button", { name: "Save" }).click();
    expect(submit).toHaveBeenCalledOnce();
    rerender(<form onSubmit={submit}><GoldButton type="submit" disabled>Save</GoldButton></form>);
    screen.getByRole("button", { name: "Save" }).click();
    expect(submit).toHaveBeenCalledOnce();
  });
});
