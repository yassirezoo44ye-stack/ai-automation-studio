/**
 * Post-login destination ("return to") for flows that leave the SPA (OAuth).
 *
 * Only same-origin, in-app paths are accepted: they must start with a single
 * "/", must not be protocol-relative ("//host") or backslash tricks ("/\host"),
 * and must not point back into an auth route (which would loop).
 */
const RETURN_TO_KEY = "flow:auth:return-to";
const AUTH_PATHS = ["/oauth-callback", "/reset-password", "/login", "/register"];
export const DEFAULT_AFTER_LOGIN = "/home";

export function isSafeInternalPath(candidate: string | null | undefined): candidate is string {
  if (!candidate || typeof candidate !== "string") return false;
  if (candidate.length > 512) return false;
  if (!candidate.startsWith("/")) return false;
  if (candidate.startsWith("//") || candidate.startsWith("/\\")) return false;
  // Reject control characters and anything URL parsing would move off-origin.
  // eslint-disable-next-line no-control-regex
  if (/[\u0000-\u001f\\]/.test(candidate)) return false;
  try {
    const base = "https://flow.invalid";
    const url = new URL(candidate, base);
    if (url.origin !== base) return false;
    if (AUTH_PATHS.some(p => url.pathname === p || url.pathname.startsWith(`${p}/`))) return false;
    if (url.pathname === "/") return false;
  } catch {
    return false;
  }
  return true;
}

/** Remember where the user was before leaving for an OAuth provider. */
export function saveReturnTo(path: string): void {
  try {
    if (isSafeInternalPath(path)) sessionStorage.setItem(RETURN_TO_KEY, path);
    else sessionStorage.removeItem(RETURN_TO_KEY);
  } catch { /* storage unavailable — fall back to the default destination */ }
}

/** Read and clear the remembered destination; always returns a safe path. */
export function consumeReturnTo(): string {
  let stored: string | null = null;
  try {
    stored = sessionStorage.getItem(RETURN_TO_KEY);
    sessionStorage.removeItem(RETURN_TO_KEY);
  } catch { /* ignore */ }
  return isSafeInternalPath(stored) ? stored : DEFAULT_AFTER_LOGIN;
}

/** Fixed OAuth failure codes (server redirect `?error=` or client-side exchange failure). */
export type OAuthErrorCode =
  | "cancelled" | "forbidden" | "rejected" | "conflict"
  | "provider_unreachable" | "unavailable" | "exchange_failed" | "failed";

const KNOWN: OAuthErrorCode[] = ["cancelled", "forbidden", "rejected", "conflict", "provider_unreachable", "unavailable", "exchange_failed", "failed"];

export function normalizeOAuthError(raw: string | null): OAuthErrorCode {
  return (KNOWN as string[]).includes(raw ?? "") ? raw as OAuthErrorCode : "failed";
}

export const OAUTH_ERROR_MESSAGES: Record<OAuthErrorCode, string> = {
  cancelled:            "أُلغي تسجيل الدخول لدى المزوّد. يمكنك المحاولة مرة أخرى.",
  forbidden:            "رفض المزوّد تسجيل الدخول. تأكد من الحساب المختار وأعد المحاولة.",
  rejected:             "انتهت صلاحية محاولة الدخول أو لم يكتمل التحقق منها. ابدأ تسجيل الدخول من جديد.",
  conflict:             "يوجد تعارض في الحساب (مثلًا البريد مرتبط بطريقة دخول أخرى). جرّب الدخول بالبريد وكلمة المرور.",
  provider_unreachable: "تعذّر الوصول إلى مزوّد الدخول الآن. أعد المحاولة بعد قليل.",
  unavailable:          "خدمة الدخول غير متاحة مؤقتًا. أعد المحاولة بعد قليل.",
  exchange_failed:      "لم نتمكن من إكمال الدخول بعد العودة من المزوّد. ابدأ تسجيل الدخول من جديد.",
  failed:               "تعذّر إكمال تسجيل الدخول. أعد المحاولة.",
};

/**
 * Guests who arrive on an auth link must see the auth form immediately, not
 * the marketing page: /reset-password?token=… opens the reset form (AuthPage
 * picks the "reset" tab from the URL) and an /oauth-callback failure opens the
 * sign-in form with the reason (AuthContext has already parsed it). /login and
 * /register open their own form, so both can be linked from emails and pages.
 */
export function initialAuthView(pathname: string): "landing" | "login" | "register" {
  const path = pathname.replace(/\/+$/, "");
  if (path === "/register") return "register";
  if (path === "/login" || path === "/reset-password" || path === "/oauth-callback") return "login";
  return "landing";
}
