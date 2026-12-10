import { render, screen, waitFor } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { AuthProvider, useAuth } from "../AuthContext";
import { saveReturnTo } from "../../features/auth/safeRedirect";

/**
 * Batch 1 / P0 auth: an OAuth round-trip must land on the saved, safe in-app
 * destination on success, and must surface a retryable reason on failure
 * instead of silently rewriting the URL to /home.
 */

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function Consumer() {
  const { user, loading, oauthError } = useAuth();
  return (
    <div>
      <div data-testid="loading">{String(loading)}</div>
      <div data-testid="user">{user?.email ?? ""}</div>
      <div data-testid="oauth-error">{oauthError ?? ""}</div>
    </div>
  );
}

const fakeUser = { id: "u1", email: "user@example.com", name: null, email_verified: true, avatar_url: null, created_at: null };

function goTo(url: string) {
  window.history.replaceState({}, "", url);
}

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn());
  localStorage.clear();
  sessionStorage.clear();
});
afterEach(() => {
  vi.unstubAllGlobals();
  goTo("/");
});

describe("OAuth callback — destination and failure", () => {
  it("success returns to the saved deep link", async () => {
    saveReturnTo("/project/11111111-1111-1111-1111-111111111111/design");
    goTo("/oauth-callback?code=one-time");
    vi.mocked(fetch)
      .mockResolvedValueOnce(json(200, { access_token: "a", refresh_token: "r" }))
      .mockResolvedValueOnce(json(200, fakeUser));
    render(<AuthProvider><Consumer /></AuthProvider>);
    await waitFor(() => expect(screen.getByTestId("user")).toHaveTextContent("user@example.com"));
    expect(window.location.pathname).toBe("/project/11111111-1111-1111-1111-111111111111/design");
    expect(screen.getByTestId("oauth-error")).toHaveTextContent("");
  });

  it("success with no saved destination lands on /home", async () => {
    goTo("/oauth-callback?code=one-time");
    vi.mocked(fetch)
      .mockResolvedValueOnce(json(200, { access_token: "a", refresh_token: "r" }))
      .mockResolvedValueOnce(json(200, fakeUser));
    render(<AuthProvider><Consumer /></AuthProvider>);
    await waitFor(() => expect(screen.getByTestId("user")).toHaveTextContent("user@example.com"));
    expect(window.location.pathname).toBe("/home");
  });

  it("an unsafe stored destination is ignored", async () => {
    sessionStorage.setItem("flow:auth:return-to", "//evil.example/steal");
    goTo("/oauth-callback?code=one-time");
    vi.mocked(fetch)
      .mockResolvedValueOnce(json(200, { access_token: "a", refresh_token: "r" }))
      .mockResolvedValueOnce(json(200, fakeUser));
    render(<AuthProvider><Consumer /></AuthProvider>);
    await waitFor(() => expect(screen.getByTestId("user")).toHaveTextContent("user@example.com"));
    expect(window.location.pathname).toBe("/home");
  });

  it("a failed exchange reports exchange_failed and does NOT go to /home", async () => {
    saveReturnTo("/project/x/build");
    goTo("/oauth-callback?code=expired");
    vi.mocked(fetch).mockResolvedValueOnce(json(400, { detail: "Invalid or expired code" }));
    render(<AuthProvider><Consumer /></AuthProvider>);
    await waitFor(() => expect(screen.getByTestId("loading")).toHaveTextContent("false"));
    expect(screen.getByTestId("oauth-error")).toHaveTextContent("exchange_failed");
    expect(screen.getByTestId("user")).toHaveTextContent("");
    expect(window.location.pathname).toBe("/");
    expect(sessionStorage.getItem("flow:auth:return-to")).toBeNull();
  });

  it("a server ?error= redirect is surfaced with its fixed code", async () => {
    goTo("/oauth-callback?error=cancelled");
    render(<AuthProvider><Consumer /></AuthProvider>);
    await waitFor(() => expect(screen.getByTestId("loading")).toHaveTextContent("false"));
    expect(screen.getByTestId("oauth-error")).toHaveTextContent("cancelled");
    expect(fetch).not.toHaveBeenCalled();
  });

  it("an unknown ?error= value is normalised, never echoed", async () => {
    goTo("/oauth-callback?error=%3Cscript%3E");
    render(<AuthProvider><Consumer /></AuthProvider>);
    await waitFor(() => expect(screen.getByTestId("oauth-error")).toHaveTextContent("failed"));
  });
});
