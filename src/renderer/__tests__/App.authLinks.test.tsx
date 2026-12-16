import { render, screen } from "@testing-library/react";
import { describe, it, expect, vi, afterEach } from "vitest";

/**
 * Batch 1 / P0: a guest who opens the password-reset email link in a fresh
 * session must see the reset form immediately — previously App started on the
 * landing page and AuthPage (which reads the token) was never mounted.
 */
const authState: { oauthError: string | null } = { oauthError: null };
vi.mock("../contexts/AuthContext", () => ({
  AuthProvider: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  useAuth: () => ({
    user: null, loading: false, bootstrapError: null, pendingMfaChallenge: null,
    oauthError: authState.oauthError, clearOAuthError: vi.fn(),
    login: vi.fn(), register: vi.fn(), completeMfa: vi.fn(), clearMfaChallenge: vi.fn(),
  }),
  MfaRequiredError: class extends Error {},
}));
vi.mock("../features/landing/LandingPage", () => ({
  LandingPage: () => <div data-testid="landing">landing</div>,
}));

import App from "../App";

afterEach(() => {
  window.history.replaceState({}, "", "/");
  authState.oauthError = null;
});

describe("App — auth links for guests", () => {
  it("/reset-password?token=… opens the reset form directly", () => {
    window.history.replaceState({}, "", "/reset-password?token=abc123");
    render(<App />);
    expect(screen.queryByTestId("landing")).not.toBeInTheDocument();
    expect(document.querySelectorAll('input[type="password"]').length).toBeGreaterThanOrEqual(2);
  });

  it("a plain visit still shows the landing page", () => {
    render(<App />);
    expect(screen.getByTestId("landing")).toBeInTheDocument();
  });

  it("an OAuth failure shows the auth form with the reason, not the landing page", () => {
    authState.oauthError = "provider_unreachable";
    render(<App />);
    expect(screen.queryByTestId("landing")).not.toBeInTheDocument();
    expect(screen.getByText(/تعذّر الوصول إلى مزوّد الدخول/)).toBeInTheDocument();
  });
});
