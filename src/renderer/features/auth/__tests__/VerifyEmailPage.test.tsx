import { render, screen, fireEvent } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { VerifyEmailPage } from "../VerifyEmailPage";

describe("VerifyEmailPage", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    window.history.replaceState(null, "", "/");
  });
  const fixture = "a".repeat(43);
  it("waits for a click, verifies once, and removes the token after success", async () => {
    window.history.replaceState(null, "", `/verify-email?token=${fixture}`);
    const request = vi.fn().mockResolvedValue({ok:true});
    vi.stubGlobal("fetch", request);
    render(<VerifyEmailPage onSignIn={vi.fn()} />);
    expect(request).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", {name:"Confirm email"}));
    expect(await screen.findByText(/email confirmed/i)).toBeInTheDocument();
    expect(window.location.search).toBe("");
    expect(request).toHaveBeenCalledExactlyOnceWith(expect.stringContaining(`/api/auth/verify-email/${fixture}`),
      expect.objectContaining({ cache:"no-store", referrerPolicy:"no-referrer" }));
  });
  it("shows a route to sign-in when a valid-format token is expired", async () => {
    window.history.replaceState(null, "", `/verify-email?token=${fixture}`);
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ok:false,status:400}));
    const onSignIn = vi.fn();
    render(<VerifyEmailPage onSignIn={onSignIn} />);
    fireEvent.click(screen.getByRole("button", {name:"Confirm email"}));
    expect(await screen.findByRole("alert")).toHaveTextContent(/invalid, expired, or already used/i);
    fireEvent.click(screen.getByRole("button", {name:/go to sign in/i}));
    expect(onSignIn).toHaveBeenCalledTimes(1);
  });
  it("does not send a malformed token to the backend", () => {
    window.history.replaceState(null, "", "/verify-email?token=invalid");
    const request = vi.fn();
    vi.stubGlobal("fetch", request);
    render(<VerifyEmailPage onSignIn={vi.fn()} />);
    expect(screen.getByRole("alert")).toBeInTheDocument();
    expect(screen.queryByRole("button", {name:"Confirm email"})).not.toBeInTheDocument();
    expect(request).not.toHaveBeenCalled();
  });
});
