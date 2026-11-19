import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
} from "react";
import type { ReactNode } from "react";
import { parseJSON } from "../utils/api";
import { consumeReturnTo, normalizeOAuthError, type OAuthErrorCode } from "../features/auth/safeRedirect";
import i18n from "../i18n";

const API = (import.meta.env.VITE_API_URL ?? "").replace(/\/+$/, "");
const REFRESH_KEY = "flow_refresh_token";

function setGlobalToken(token: string | null) {
  (window as unknown as Record<string, string | null>).__flow_access_token = token;
}

export interface AuthUser {
  id: string;
  email: string;
  name: string | null;
  email_verified: boolean;
  avatar_url: string | null;
  created_at: string | null;
  /** From GET /api/auth/me only: false for OAuth-only accounts. */
  has_password?: boolean;
  /** From GET /api/auth/me only. */
  mfa_enabled?: boolean;
}

export interface MfaChallenge {
  token: string;
  remember: boolean;
}

/** Thrown by login() when the backend requires MFA before completing the session. */
// eslint-disable-next-line react-refresh/only-export-components
export class MfaRequiredError extends Error {
  readonly challengeToken: string;
  readonly remember: boolean;
  constructor(challengeToken: string, remember: boolean) {
    super("mfa_required");
    this.name = "MfaRequiredError";
    this.challengeToken = challengeToken;
    this.remember = remember;
  }
}

interface AuthContextType {
  user: AuthUser | null;
  accessToken: string | null;
  loading: boolean;
  /** Set when bootstrap refresh fails due to a backend/network error (not when simply logged out). */
  bootstrapError: string | null;
  /**
   * Set when an OAuth callback exchange returned mfa_required instead of a full session.
   * AuthPage should detect this and show the MFA challenge screen.
   */
  pendingMfaChallenge: MfaChallenge | null;
  /** Clear the pending MFA challenge (e.g. user cancelled). */
  clearMfaChallenge: () => void;
  /**
   * Set when an OAuth round-trip failed (server redirected with ?error=, or the
   * code exchange failed). AuthPage shows the reason and a retry instead of the
   * user silently landing back on the landing page.
   */
  oauthError: OAuthErrorCode | null;
  clearOAuthError: () => void;
  /**
   * Throws MfaRequiredError if the backend requires MFA before completing the session.
   * Caller should catch it and show the MFA challenge screen.
   */
  login: (email: string, password: string, remember?: boolean) => Promise<void>;
  /** Complete an in-progress MFA challenge after login() threw MfaRequiredError. */
  completeMfa: (code: string, challengeToken: string, remember: boolean) => Promise<void>;
  register: (name: string, email: string, password: string) => Promise<{ message: string; email_sent?: boolean }>;
  logout: () => Promise<void>;
  updateProfile: (data: { name?: string; avatar_url?: string }) => Promise<void>;
  refreshUser: () => Promise<void>;
}

const AuthContext = createContext<AuthContextType | null>(null);

// eslint-disable-next-line react-refresh/only-export-components
export function useAuth(): AuthContextType {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used within AuthProvider");
  return ctx;
}

async function apiFetch(path: string, init?: RequestInit, token?: string): Promise<Response> {
  try {
    return await fetch(`${API}${path}`, {
      ...init,
      headers: {
        "Content-Type": "application/json",
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...(init?.headers as Record<string, string> ?? {}),
      },
    });
  } catch (err) {
    // A rejected fetch() (as opposed to a non-2xx response, which resolves
    // normally) means the request never reached the server — DNS failure,
    // connection refused, mixed HTTP/HTTPS content, or a CORS preflight the
    // backend rejected. The browser's own message ("Failed to fetch") is
    // accurate but gives no next step, so surface the actual URL and the
    // two most common causes for this app's split-deployment setup
    // (Vercel frontend + Render backend) without discarding the original error.
    const detail = err instanceof Error ? err.message : String(err);
    throw new Error(
      `Cannot reach ${API || "(empty VITE_API_URL)"}${path}. Check that VITE_API_URL is set correctly and that the backend's EXTRA_CORS_ORIGINS includes this frontend's origin. (${detail})`,
    );
  }
}

const REFRESH_429_RETRIES = 3;
const REFRESH_429_MAX_WAIT_MS = 5_000;

const sleep = (ms: number) => new Promise<void>(resolve => setTimeout(resolve, ms));

/** Delay before retrying a 429'd refresh: the server's Retry-After, capped. */
function retryAfterMs(res: Response): number {
  const secs = Number(res.headers.get("Retry-After"));
  const ms = Number.isFinite(secs) && secs > 0 ? secs * 1000 : 1000;
  return Math.min(ms, REFRESH_429_MAX_WAIT_MS);
}

function postRefresh(refreshToken: string): Promise<Response> {
  return apiFetch("/api/auth/refresh", {
    method: "POST",
    body: JSON.stringify({ refresh_token: refreshToken }),
  });
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [accessToken, setAccessToken] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [bootstrapError, setBootstrapError] = useState<string | null>(null);
  const [pendingMfaChallenge, setPendingMfaChallenge] = useState<MfaChallenge | null>(null);
  const [oauthError, setOauthError] = useState<OAuthErrorCode | null>(null);
  const clearOAuthError = useCallback(() => setOauthError(null), []);
  // True while an MFA challenge that came from an OAuth round-trip is pending,
  // so completeMfa() can send the user to their saved destination afterwards.
  const oauthMfaPendingRef = useRef(false);
  const refreshTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  // Ref lets scheduleRefresh call doRefresh without creating a circular dep
  const doRefreshRef = useRef<() => Promise<{ token: string | null; networkError?: string }>>(async () => ({ token: null }));
  // Ref lets scheduleRefresh call itself (from within its own setTimeout) without a self-referential closure
  const scheduleRefreshRef = useRef<(delayMs?: number) => void>(() => {});
  // Dedupes concurrent doRefresh() calls (StrictMode double-invoking the
  // bootstrap effect, or a scheduled refresh racing a manual one) onto a
  // single in-flight request. Without this, two /api/auth/refresh calls
  // race with the same stored token; the backend rotates it on the first
  // and 401s the second, whose "legitimately expired" handling then clears
  // the session the first call just established.
  const refreshInFlightRef = useRef<Promise<{ token: string | null; networkError?: string }> | null>(null);

  const scheduleRefresh = useCallback((delayMs = 13 * 60 * 1000) => {
    if (refreshTimerRef.current) clearTimeout(refreshTimerRef.current);
    // Refresh 2 min before expiry (access tokens last 15 min).
    // On network error, retry with exponential backoff capped at 5 min.
    refreshTimerRef.current = setTimeout(async () => {
      const { token, networkError } = await doRefreshRef.current();
      if (token) {
        scheduleRefreshRef.current();
      } else if (networkError) {
        const backoff = Math.min(delayMs * 2, 5 * 60 * 1000);
        scheduleRefreshRef.current(backoff);
      }
      // If token is null and no networkError, the session was legitimately
      // expired — doRefresh already called logout(); do not reschedule.
    }, delayMs);
  }, []);

  useEffect(() => {
    scheduleRefreshRef.current = scheduleRefresh;
  }, [scheduleRefresh]);

  const doRefresh = useCallback((): Promise<{ token: string | null; networkError?: string }> => {
    if (refreshInFlightRef.current) return refreshInFlightRef.current;

    const run = async (): Promise<{ token: string | null; networkError?: string }> => {
      const stored = localStorage.getItem(REFRESH_KEY);
      if (!stored) return { token: null };
      try {
        // A 429 here means "slow down", not "session broken": wait as the
        // server asks (capped so a page load never hangs long) and try
        // again instead of putting the user behind a full-screen error.
        let res = await postRefresh(stored);
        for (let attempt = 0; res.status === 429 && attempt < REFRESH_429_RETRIES; attempt++) {
          await sleep(retryAfterMs(res));
          res = await postRefresh(stored);
        }
        if (res.status === 429) {
          return { token: null, networkError: "Too many requests right now. Please wait a moment and try again." };
        }
        if (res.status === 401) {
          // Token is legitimately expired/revoked — clear session, not an error.
          // AUDIT FIX: this is the most common way a session actually ends
          // (natural refresh-token expiry, not an explicit Logout click) —
          // previously only REFRESH_KEY/JWT state was cleared here, leaving
          // sub_token (30-day TTL, independent of this JWT) and the org
          // selection still live, the same leak logout() below was fixed
          // for. Kept as a literal copy of logout()'s cleanup (not a shared
          // helper) to keep this fix minimal and each call site independently
          // readable.
          localStorage.removeItem(REFRESH_KEY);
          localStorage.removeItem("sub_token");
          localStorage.removeItem("flow_current_org_id");
          delete (window as unknown as Record<string, unknown>).__flow_org_id;
          setGlobalToken(null);
          setUser(null);
          setAccessToken(null);
          return { token: null };
        }
        if (!res.ok) {
          // 5xx or unexpected — backend problem, keep the stored token for retry
          return { token: null, networkError: i18n.t("common:boot.serverError", { status: res.status }) };
        }
        const data = await parseJSON<{ access_token: string; refresh_token: string; sub_token?: string }>(res, "/api/auth/refresh");
        localStorage.setItem(REFRESH_KEY, data.refresh_token);
        // SUB_TOKEN_P0_DECISION.md Option A: sub_token now has a short TTL and
        // is re-minted by the backend on every refresh — store the new one
        // here the same way login/oauth-exchange already do, or it would go
        // stale ~20 min after login despite the session otherwise staying alive.
        if (data.sub_token) localStorage.setItem("sub_token", data.sub_token);
        setGlobalToken(data.access_token);
        setAccessToken(data.access_token);
        scheduleRefresh();
        return { token: data.access_token };
      } catch {
        return { token: null, networkError: "Cannot reach the server. Check your connection." };
      }
    };

    const promise = run().finally(() => { refreshInFlightRef.current = null; });
    refreshInFlightRef.current = promise;
    return promise;
  }, [scheduleRefresh]);

  // Keep ref in sync so scheduleRefresh always calls the latest version
  useEffect(() => {
    doRefreshRef.current = doRefresh;
  }, [doRefresh]);

  // Expose the deduped refresh function so shared/utils/api.ts's apiFetch
  // can trigger a silent refresh-and-retry on a backend-flagged expired-JWT
  // 401, without this module importing React context machinery — same
  // window-global-bridge pattern OrgContext already uses for org id.
  useEffect(() => {
    (window as unknown as Record<string, typeof doRefresh>).__flow_refresh_fn = doRefresh;
    return () => {
      delete (window as unknown as Record<string, unknown>).__flow_refresh_fn;
    };
  }, [doRefresh]);

  const fetchMe = useCallback(async (token: string) => {
    const res = await apiFetch("/api/auth/me", {}, token);
    if (res.status === 401) {
      // Token was revoked server-side — clear the local session.
      // AUDIT FIX: same sub_token/org leak as doRefresh's 401 branch above
      // and logout() below — see that comment for the full rationale.
      localStorage.removeItem(REFRESH_KEY);
      localStorage.removeItem("sub_token");
      localStorage.removeItem("flow_current_org_id");
      delete (window as unknown as Record<string, unknown>).__flow_org_id;
      setGlobalToken(null);
      setUser(null);
      setAccessToken(null);
      return;
    }
    if (!res.ok) {
      // 5xx or transient error — keep existing user state, do not log out.
      console.warn("[auth] /api/auth/me returned", res.status, "— keeping session");
      return;
    }
    const u = await parseJSON<AuthUser>(res, "/api/auth/me");
    setUser(u);
  }, []);

  // Bootstrap from stored refresh token on mount (+ handle OAuth callback)
  useEffect(() => {
    void (async () => {
      // OAuth callback: /oauth-callback?code=<one-time exchange code>
      // (tokens themselves never appear in the URL — redeemed server-side
      // below via POST /api/auth/oauth-exchange, see app/routers/auth_users.py)
      if (window.location.pathname === "/oauth-callback") {
        const params = new URLSearchParams(window.location.search);
        const code = params.get("code");
        const serverError = params.get("error");
        if (!code) {
          // The server redirected here with a fixed ?error= code (or the URL is
          // malformed). Surface it on the auth screen; never land on /home.
          setOauthError(normalizeOAuthError(serverError));
          consumeReturnTo(); // drop the stale destination
          window.history.replaceState({}, "", "/");
          setLoading(false);
          return;
        }
        {
          let signedIn = false;
          let mfaPending = false;
          try {
            const res = await apiFetch("/api/auth/oauth-exchange", {
              method: "POST",
              body: JSON.stringify({ code }),
            });
            const data = await parseJSON<{
              access_token?: string;
              refresh_token?: string;
              sub_token?: string;
              mfa_required?: boolean;
              challenge_token?: string;
            }>(res, "/api/auth/oauth-exchange");
            if (data.mfa_required && data.challenge_token) {
              // OAuth user has MFA enabled — show challenge screen before completing session.
              // remember=true for OAuth (long-lived session matches OAuth expectations).
              setPendingMfaChallenge({ token: data.challenge_token, remember: true });
              mfaPending = true;
              oauthMfaPendingRef.current = true;
            } else if (data.access_token && data.refresh_token) {
              localStorage.setItem(REFRESH_KEY, data.refresh_token);
              if (data.sub_token) localStorage.setItem("sub_token", data.sub_token);
              setGlobalToken(data.access_token);
              setAccessToken(data.access_token);
              await fetchMe(data.access_token);
              scheduleRefresh();
              signedIn = true;
            }
          } catch (err) {
            console.warn("[auth] OAuth exchange failed", err);
          }
          // Success → the in-app destination saved before leaving for the
          // provider (validated as a safe internal path), else /home.
          // MFA pending → stay on the auth screen until the challenge is done
          // (the destination stays stored for after MFA).
          // Failure → the auth screen with an explicit, retryable reason.
          if (signedIn) {
            window.history.replaceState({}, "", consumeReturnTo());
          } else if (mfaPending) {
            window.history.replaceState({}, "", "/");
          } else {
            setOauthError("exchange_failed");
            consumeReturnTo();
            window.history.replaceState({}, "", "/");
          }
          setLoading(false);
          return;
        }
      }

      const stored = localStorage.getItem(REFRESH_KEY);
      if (!stored) { setLoading(false); return; }
      const { token, networkError } = await doRefresh();
      if (networkError) {
        setBootstrapError(networkError);
      } else if (token) {
        await fetchMe(token);
      }
      setLoading(false);
    })();
    return () => { if (refreshTimerRef.current) clearTimeout(refreshTimerRef.current); };
  }, [doRefresh, fetchMe, scheduleRefresh]);

  const login = useCallback(async (email: string, password: string, remember = false) => {
    const res = await apiFetch("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password, remember }),
    });
    if (!res.ok) {
      // parseJSON throws APIError for any non-2xx before reading the body,
      // so calling it here always loses the actual backend message. Read the
      // body directly instead so "Invalid email or password" (401) etc. reach
      // the user rather than the generic "Login failed" fallback.
      let detail = "Login failed";
      try {
        const body = await res.json() as { detail?: string };
        if (body?.detail) detail = body.detail;
      } catch {
        // non-JSON body — keep the fallback
      }
      throw new Error(detail);
    }
    // Backend returns HTTP 200 in both cases: completed session OR mfa_required.
    // Check for mfa_required before trying to read session tokens.
    const data = await parseJSON<{
      access_token?: string;
      refresh_token?: string;
      sub_token?: string;
      user?: AuthUser;
      mfa_required?: boolean;
      challenge_token?: string;
    }>(res, "/api/auth/login");
    if (data.mfa_required && data.challenge_token) {
      throw new MfaRequiredError(data.challenge_token, remember);
    }
    if (!data.access_token || !data.refresh_token || !data.user) {
      throw new Error("Unexpected response from server. Please try again.");
    }
    localStorage.setItem(REFRESH_KEY, data.refresh_token);
    if (data.sub_token) localStorage.setItem("sub_token", data.sub_token);
    setGlobalToken(data.access_token);
    setAccessToken(data.access_token);
    setUser(data.user);
    scheduleRefresh();
  }, [scheduleRefresh]);

  const register = useCallback(async (name: string, email: string, password: string) => {
    const res = await apiFetch("/api/auth/register", {
      method: "POST",
      body: JSON.stringify({ name, email, password }),
    });
    if (!res.ok) {
      // parseJSON throws APIError for any non-2xx before reading the body,
      // so calling it here always loses the actual backend message. Read the
      // body directly instead so "Email already registered" (409), validation
      // errors (422), etc. reach the user rather than the generic fallback.
      let detail = "Registration failed";
      try {
        const body = await res.json() as { detail?: string };
        if (body?.detail) detail = body.detail;
      } catch {
        // non-JSON body — keep the fallback
      }
      throw new Error(detail);
    }
    return parseJSON<{ message: string; email_sent?: boolean }>(res, "/api/auth/register");
  }, []);

  const logout = useCallback(async () => {
    const stored = localStorage.getItem(REFRESH_KEY);
    if (stored) {
      await apiFetch("/api/auth/logout", {
        method: "POST",
        body: JSON.stringify({ refresh_token: stored }),
      }).catch(() => {});
    }
    localStorage.removeItem(REFRESH_KEY);
    // Previously left untouched: a stale, still-cryptographically-valid
    // sub_token (30-day TTL, independent of this JWT logout entirely)
    // remained fully usable by anything sending X-Sub-Token until it
    // naturally expired or the next login overwrote it. Also clear
    // OrgContext's persisted/global org selection here directly (rather
    // than via a cross-import — OrgContext already depends on AuthContext,
    // so the reverse would be circular) so a subsequent login by a
    // different user on the same device can't inherit the previous user's
    // org context for the brief window before OrgProvider re-fetches.
    localStorage.removeItem("sub_token");
    localStorage.removeItem("flow_current_org_id");
    delete (window as unknown as Record<string, unknown>).__flow_org_id;
    setGlobalToken(null);
    setUser(null);
    setAccessToken(null);
    if (refreshTimerRef.current) clearTimeout(refreshTimerRef.current);
  }, []);

  const updateProfile = useCallback(async (data: { name?: string; avatar_url?: string }) => {
    if (!accessToken) throw new Error("Not authenticated");
    const res = await apiFetch("/api/auth/me", { method: "PUT", body: JSON.stringify(data) }, accessToken);
    if (!res.ok) {
      const err = await parseJSON<{ detail?: string }>(res, "PUT /api/auth/me").catch(() => ({ detail: "Update failed" }));
      throw new Error(err.detail ?? "Update failed");
    }
    const updated = await parseJSON<AuthUser>(res, "/api/auth/me");
    setUser(updated);
  }, [accessToken]);

  const refreshUser = useCallback(async () => {
    if (!accessToken) return;
    await fetchMe(accessToken);
  }, [accessToken, fetchMe]);

  const clearMfaChallenge = useCallback(() => {
    oauthMfaPendingRef.current = false;
    setPendingMfaChallenge(null);
  }, []);

  const completeMfa = useCallback(async (code: string, challengeToken: string, remember: boolean) => {
    const res = await apiFetch("/api/auth/login/mfa", {
      method: "POST",
      body: JSON.stringify({ challenge_token: challengeToken, code, remember }),
    });
    if (!res.ok) {
      let detail = "Verification failed";
      try {
        const body = await res.json() as { detail?: string };
        if (body?.detail) detail = body.detail;
      } catch {
        // non-JSON body — keep the fallback
      }
      throw new Error(detail);
    }
    const data = await parseJSON<{ access_token: string; refresh_token: string; sub_token?: string; user: AuthUser }>(
      res, "/api/auth/login/mfa",
    );
    localStorage.setItem(REFRESH_KEY, data.refresh_token);
    if (data.sub_token) localStorage.setItem("sub_token", data.sub_token);
    setGlobalToken(data.access_token);
    setAccessToken(data.access_token);
    if (oauthMfaPendingRef.current) {
      oauthMfaPendingRef.current = false;
      window.history.replaceState({}, "", consumeReturnTo());
    }
    setUser(data.user);
    setPendingMfaChallenge(null);
    scheduleRefresh();
  }, [scheduleRefresh]);

  return (
    <AuthContext.Provider value={{
      user, accessToken, loading, bootstrapError,
      pendingMfaChallenge, clearMfaChallenge,
      oauthError, clearOAuthError,
      login, completeMfa, register, logout, updateProfile, refreshUser,
    }}>
      {children}
    </AuthContext.Provider>
  );
}
