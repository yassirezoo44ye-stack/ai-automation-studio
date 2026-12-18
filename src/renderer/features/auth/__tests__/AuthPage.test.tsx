import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { AuthPage } from "../AuthPage";
import { MfaRequiredError } from "../../../contexts/AuthContext";
import { oauthStartUrl } from "../oauth";
vi.mock("../oauth", () => ({ oauthStartUrl: vi.fn() }));

const login = vi.fn();
const register = vi.fn();
const completeMfa = vi.fn();
const clearMfaChallenge = vi.fn();
const clearOAuthError = vi.fn();
const authState: { oauthError: string | null } = { oauthError: null };
vi.mock("../../../contexts/AuthContext", () => ({
  useAuth: () => ({
    login,
    register,
    completeMfa,
    clearMfaChallenge,
    pendingMfaChallenge: null,
    oauthError: authState.oauthError,
    clearOAuthError,
  }),
  // Re-export the class so AuthPage's instanceof check works in tests
  MfaRequiredError: class MfaRequiredError extends Error {
    challengeToken: string;
    remember: boolean;
    constructor(challengeToken: string, remember: boolean) {
      super("mfa_required");
      this.name = "MfaRequiredError";
      this.challengeToken = challengeToken;
      this.remember = remember;
    }
  },
}));

describe("OAuth start recovery", () => {
  beforeEach(() => vi.clearAllMocks());
  it("blocks competing starts while the first request is pending", () => {
    vi.mocked(oauthStartUrl).mockImplementationOnce(() => new Promise(() => {}));
    render(<AuthPage />);
    fireEvent.click(screen.getByRole("button", { name: "Google" }));
    fireEvent.click(screen.getByRole("button", { name: "GitHub" }));
    expect(oauthStartUrl).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("button", { name: "Microsoft" })).toBeDisabled();
  });
  it("re-enables sign-in choices after configuration failure", async () => {
    vi.mocked(oauthStartUrl).mockRejectedValueOnce(new Error("تعذر الاتصال بخدمة تسجيل الدخول"));
    render(<AuthPage />);
    fireEvent.click(screen.getByRole("button", { name: "Google" }));
    expect(await screen.findByText("تعذر الاتصال بخدمة تسجيل الدخول")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Google" })).toBeEnabled();
  });
});

describe("OAuth return failure (from AuthContext)", () => {
  afterEach(() => { authState.oauthError = null; });
  it("shows a clear, dismissible reason instead of a silent bounce", () => {
    authState.oauthError = "cancelled";
    render(<AuthPage />);
    expect(screen.getByText(/أُلغي تسجيل الدخول/)).toBeInTheDocument();
    // Provider buttons stay available for an immediate retry.
    expect(screen.getByRole("button", { name: "Google" })).toBeEnabled();
  });
  it("starting OAuth remembers the current in-app page as the destination", () => {
    sessionStorage.clear();
    window.history.replaceState({}, "", "/project/p1/design");
    vi.mocked(oauthStartUrl).mockImplementationOnce(() => new Promise(() => {}));
    render(<AuthPage />);
    fireEvent.click(screen.getByRole("button", { name: "Google" }));
    expect(sessionStorage.getItem("flow:auth:return-to")).toBe("/project/p1/design");
    window.history.replaceState({}, "", "/");
  });
});

// ── Reset-password tab (URL-driven) ─────────────────────────────────────────

describe("AuthPage — password reset tab (URL token flow)", () => {
  const originalPathname  = window.location.pathname;
  const originalSearch    = window.location.search;
  const replaceStateSpy   = vi.spyOn(window.history, "replaceState");

  afterEach(() => {
    // Restore URL after each test so other suites see the normal '/' path
    Object.defineProperty(window, "location", {
      value: { ...window.location, pathname: originalPathname, search: originalSearch },
      writable: true,
      configurable: true,
    });
    replaceStateSpy.mockClear();
  });

  function setResetUrl(token: string) {
    Object.defineProperty(window, "location", {
      value: { ...window.location, pathname: "/reset-password", search: `?token=${token}` },
      writable: true,
      configurable: true,
    });
  }

  it("shows the reset-password form when the URL is /reset-password?token=...", () => {
    setResetUrl("abc123");
    render(<AuthPage />);
    expect(screen.getByText(/enter a new password/i)).toBeInTheDocument();
    // Login/Register tabs should NOT be visible on the reset view
    expect(screen.queryByRole("tab", { name: /sign in/i })).not.toBeInTheDocument();
  });

  it("cleans the token from the URL bar on mount (token is sensitive)", () => {
    setResetUrl("secret-token");
    render(<AuthPage />);
    expect(replaceStateSpy).toHaveBeenCalledWith(null, "", "/");
  });

  it("does not switch to reset tab when URL has no token param", () => {
    Object.defineProperty(window, "location", {
      value: { ...window.location, pathname: "/reset-password", search: "" },
      writable: true,
      configurable: true,
    });
    render(<AuthPage />);
    // Without a token, we stay on the default login tab
    expect(screen.queryByText(/enter a new password/i)).not.toBeInTheDocument();
    expect(screen.getByRole("tab", { name: /sign in/i })).toBeInTheDocument();
  });

  it("reset form shows validation error when passwords do not match", async () => {
    setResetUrl("tok1");
    render(<AuthPage />);
    fireEvent.change(screen.getByLabelText(/^password/i), { target: { value: "NewPass1!" } });
    fireEvent.change(screen.getByLabelText(/confirm password/i), { target: { value: "Different1!" } });
    fireEvent.click(screen.getByRole("button", { name: /set new password/i }));
    await waitFor(() => expect(screen.getByText("Passwords do not match")).toBeInTheDocument());
  });

  it("on reset success, shows a success banner and a back-to-sign-in button", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({
      ok: true, status: 200,
      headers: { get: () => "application/json" },
      text: async () => JSON.stringify({ message: "Password reset successful" }),
    }));
    setResetUrl("valid-token");
    render(<AuthPage />);
    fireEvent.change(screen.getByLabelText(/^password/i), { target: { value: "Str0ngPass!" } });
    fireEvent.change(screen.getByLabelText(/confirm password/i), { target: { value: "Str0ngPass!" } });
    fireEvent.click(screen.getByRole("button", { name: /set new password/i }));
    await waitFor(() => expect(screen.getByText(/password updated/i)).toBeInTheDocument());
    expect(screen.getByRole("button", { name: /back to sign in/i })).toBeInTheDocument();
    vi.unstubAllGlobals();
  });
});

// ── Login form ───────────────────────────────────────────────────────────────

describe("AuthPage — login form (framework flagship migration)", () => {
  beforeEach(() => { login.mockReset(); register.mockReset(); });

  it("shows field errors and does not call login when submitted empty — no silent failure, no alert()", () => {
    const alertSpy = vi.spyOn(window, "alert");
    render(<AuthPage />);
    fireEvent.click(screen.getByRole("button", { name: /sign in$/i }));
    expect(screen.getByText("Email is required")).toBeInTheDocument();
    expect(screen.getByText("Password is required")).toBeInTheDocument();
    expect(login).not.toHaveBeenCalled();
    expect(alertSpy).not.toHaveBeenCalled();
  });

  it("rejects a malformed email with a field-level error before ever calling login", () => {
    render(<AuthPage />);
    fireEvent.change(screen.getByLabelText(/email/i), { target: { value: "not-an-email" } });
    fireEvent.click(screen.getByRole("button", { name: /sign in$/i }));
    expect(screen.getByText(/enter a valid email/i)).toBeInTheDocument();
    expect(login).not.toHaveBeenCalled();
  });

  it("calls login with the entered credentials once the form is valid", async () => {
    login.mockResolvedValueOnce(undefined);
    render(<AuthPage />);
    fireEvent.change(screen.getByLabelText(/email/i), { target: { value: "user@example.com" } });
    fireEvent.change(screen.getByLabelText(/^password/i), { target: { value: "secret123" } });
    fireEvent.click(screen.getByRole("button", { name: /sign in$/i }));
    await waitFor(() => expect(login).toHaveBeenCalledWith("user@example.com", "secret123", false));
  });

  it("surfaces a rejected login as a visible error banner, not a swallowed exception", async () => {
    login.mockRejectedValueOnce(new Error("Invalid credentials"));
    render(<AuthPage />);
    fireEvent.change(screen.getByLabelText(/email/i), { target: { value: "user@example.com" } });
    fireEvent.change(screen.getByLabelText(/^password/i), { target: { value: "secret123" } });
    fireEvent.click(screen.getByRole("button", { name: /sign in$/i }));
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Invalid credentials"));
  });

  it("disables the submit button while the login request is in flight, preventing a duplicate submit", async () => {
    let resolveLogin!: () => void;
    login.mockImplementationOnce(() => new Promise<void>(resolve => { resolveLogin = resolve; }));
    render(<AuthPage />);
    fireEvent.change(screen.getByLabelText(/email/i), { target: { value: "user@example.com" } });
    fireEvent.change(screen.getByLabelText(/^password/i), { target: { value: "secret123" } });
    const submitBtn = screen.getByRole("button", { name: /sign in$/i });
    fireEvent.click(submitBtn);
    await waitFor(() => expect(screen.getByRole("button", { name: /signing in/i })).toBeDisabled());
    fireEvent.click(screen.getByRole("button", { name: /signing in/i })); // duplicate click while in flight
    expect(login).toHaveBeenCalledTimes(1);
    resolveLogin();
  });

  it("register form rejects a mismatched confirm-password before calling register", () => {
    render(<AuthPage />);
    fireEvent.click(screen.getByRole("tab", { name: /create account/i }));
    fireEvent.change(screen.getByLabelText(/^name/i), { target: { value: "Ada" } });
    fireEvent.change(screen.getByLabelText(/^email/i), { target: { value: "ada@example.com" } });
    fireEvent.change(screen.getByLabelText(/^password/i), { target: { value: "password1" } });
    fireEvent.change(screen.getByLabelText(/confirm password/i), { target: { value: "different1" } });
    fireEvent.click(screen.getByRole("button", { name: /create account$/i }));
    expect(screen.getByText("Passwords do not match")).toBeInTheDocument();
    expect(register).not.toHaveBeenCalled();
  });

  function submitValidRegister() {
    render(<AuthPage />);
    fireEvent.click(screen.getByRole("tab", { name: /create account/i }));
    fireEvent.change(screen.getByLabelText(/^name/i), { target: { value: "Ada" } });
    fireEvent.change(screen.getByLabelText(/^email/i), { target: { value: "ada@example.com" } });
    fireEvent.change(screen.getByLabelText(/^password/i), { target: { value: "password1" } });
    fireEvent.change(screen.getByLabelText(/confirm password/i), { target: { value: "password1" } });
    fireEvent.click(screen.getByRole("button", { name: /create account$/i }));
  }

  it("after sign-up, says the link was sent when the email went out", async () => {
    register.mockResolvedValueOnce({ message: "ok", email_sent: true });
    submitValidRegister();
    expect(await screen.findByText(/We sent a verification link to ada@example.com/)).toBeInTheDocument();
  });

  it("after sign-up, says the email failed (not 'check your inbox') when sending failed", async () => {
    register.mockResolvedValueOnce({ message: "created", email_sent: false });
    submitValidRegister();
    expect(await screen.findByRole("alert")).toHaveTextContent(/couldn't send the verification email/);
    expect(screen.queryByText(/We sent a verification link/)).not.toBeInTheDocument();
  });
});

// ── MFA challenge flow ────────────────────────────────────────────────────────

describe("AuthPage — MFA challenge flow", () => {
  beforeEach(() => {
    login.mockReset();
    completeMfa.mockReset();
    clearMfaChallenge.mockReset();
  });

  it("shows MFA form and hides tabs after login() throws MfaRequiredError", async () => {
    login.mockRejectedValueOnce(new MfaRequiredError("tok123", false));
    render(<AuthPage />);
    fireEvent.change(screen.getByLabelText(/email/i), { target: { value: "user@example.com" } });
    fireEvent.change(screen.getByLabelText(/^password/i), { target: { value: "secret123" } });
    fireEvent.click(screen.getByRole("button", { name: /sign in$/i }));
    await waitFor(() => expect(screen.getByLabelText(/verification code/i)).toBeInTheDocument());
    expect(screen.queryByRole("tab", { name: /sign in/i })).not.toBeInTheDocument();
  });

  it("calls completeMfa with trimmed code, challenge token, and remember flag", async () => {
    login.mockRejectedValueOnce(new MfaRequiredError("challenge-abc", true));
    completeMfa.mockResolvedValueOnce(undefined);
    render(<AuthPage />);
    fireEvent.change(screen.getByLabelText(/email/i), { target: { value: "user@example.com" } });
    fireEvent.change(screen.getByLabelText(/^password/i), { target: { value: "secret123" } });
    fireEvent.click(screen.getByRole("button", { name: /sign in$/i }));
    await waitFor(() => expect(screen.getByLabelText(/verification code/i)).toBeInTheDocument());
    fireEvent.change(screen.getByLabelText(/verification code/i), { target: { value: "123456" } });
    fireEvent.click(screen.getByRole("button", { name: /^verify$/i }));
    await waitFor(() =>
      expect(completeMfa).toHaveBeenCalledWith("123456", "challenge-abc", true),
    );
  });

  it("clicking cancel clears the MFA challenge and returns to sign-in tab", async () => {
    login.mockRejectedValueOnce(new MfaRequiredError("tok-xyz", false));
    render(<AuthPage />);
    fireEvent.change(screen.getByLabelText(/email/i), { target: { value: "user@example.com" } });
    fireEvent.change(screen.getByLabelText(/^password/i), { target: { value: "secret123" } });
    fireEvent.click(screen.getByRole("button", { name: /sign in$/i }));
    await waitFor(() => expect(screen.getByLabelText(/verification code/i)).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: /back to sign in/i }));
    await waitFor(() => expect(screen.getByRole("tab", { name: /sign in/i })).toBeInTheDocument());
    expect(screen.queryByLabelText(/verification code/i)).not.toBeInTheDocument();
    expect(clearMfaChallenge).toHaveBeenCalled();
  });
});

describe("email verification recovery at sign-in", () => {
  afterEach(() => vi.unstubAllGlobals());
  it("offers resend without retrying the failed login or sending the password", async () => {
    login.mockRejectedValueOnce(new Error("email_not_verified"));
    const request = vi.fn().mockResolvedValue(new Response(JSON.stringify({ message: "accepted" }), {
      status: 200, headers: { "content-type": "application/json" },
    }));
    vi.stubGlobal("fetch", request);
    render(<AuthPage />);
    fireEvent.change(screen.getByLabelText(/email/i), { target: { value: "fixture@example.com" } });
    fireEvent.change(screen.getByLabelText(/^password/i), { target: { value: "fixture123" } });
    fireEvent.click(screen.getByRole("button", { name: /sign in$/i }));
    expect(await screen.findByText(/your email is unverified/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /retry/i })).not.toBeInTheDocument();
    expect(request).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: /resend verification/i }));
    expect(await screen.findByText(/a new link was requested/i)).toBeInTheDocument();
    expect(request).toHaveBeenCalledExactlyOnceWith(expect.stringContaining("/api/auth/resend-verification"),
      expect.objectContaining({ method: "POST", body: JSON.stringify({ email: "fixture@example.com" }) }));
  });
});

describe("AuthPage — terms consent", () => {
  it("links the Terms and Privacy Policy on sign-in and sign-up (OAuth can create accounts on both)", () => {
    render(<AuthPage initialTab="register" />);
    const note = screen.getByTestId("consent-note");
    expect(note.querySelector('a[href="/terms"]')).not.toBeNull();
    expect(note.querySelector('a[href="/privacy"]')).not.toBeNull();
    fireEvent.click(screen.getByRole("tab", { name: /sign in/i }));
    expect(screen.getByTestId("consent-note")).toBeInTheDocument();
  });
});
