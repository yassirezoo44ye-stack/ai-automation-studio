import { useState } from "react";
import { useTranslation } from "react-i18next";
import { apiFetch } from "../../utils/api";
import { useAuth } from "../../contexts/AuthContext";
import { GlassCard } from "../../shared/ui/gold";

/**
 * Permanent account deletion. Kept behind a collapsed section: it is rarely
 * needed and cannot be undone. Password accounts confirm with their password;
 * accounts created with Google/GitHub/Microsoft confirm with their email.
 */
export function DeleteAccountSection() {
  const { t } = useTranslation("settings");
  const { user, logout } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const emailMatches = !!user && email.trim().toLowerCase() === user.email.trim().toLowerCase();

  async function onDelete(event: React.FormEvent) {
    event.preventDefault();
    if (!emailMatches || busy) return;
    setBusy(true);
    setError(null);
    try {
      const res = await apiFetch("/api/auth/me", {
        method: "DELETE",
        body: JSON.stringify({ email: email.trim(), password }),
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({})) as { detail?: string };
        setError(body.detail === "Invalid credentials" ? t("account.wrongPassword") : t("account.deleteFailed"));
        return;
      }
      await logout();
      window.location.assign("/");
    } catch {
      setError(t("account.deleteFailed"));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16, maxWidth: 600 }}>
      <GlassCard lift={false}>
        <div style={{ fontSize: 13, color: "var(--t4)" }}>{t("account.signedInAs")}</div>
        <div style={{ fontSize: 15, color: "var(--t1)", marginTop: 4 }} dir="ltr">{user?.email}</div>
        <div style={{ fontSize: 13, marginTop: 12, display: "flex", gap: 16 }}>
          <a href="/privacy">{t("account.privacy")}</a>
          <a href="/terms">{t("account.terms")}</a>
        </div>
      </GlassCard>

      <details className="settings-danger">
        <summary style={{ cursor: "pointer", color: "var(--red)", fontWeight: 600 }}>{t("account.deleteHeading")}</summary>
        <form onSubmit={onDelete} style={{ display: "flex", flexDirection: "column", gap: 10, marginTop: 12 }}>
          <p style={{ fontSize: 13, color: "var(--t3)", margin: 0 }}>{t("account.deleteWarning")}</p>
          <label style={{ display: "flex", flexDirection: "column", gap: 4, fontSize: 13 }}>
            {t("account.confirmEmail")}
            <input type="email" value={email} onChange={e => setEmail(e.target.value)} autoComplete="off" dir="ltr" required />
          </label>
          <label style={{ display: "flex", flexDirection: "column", gap: 4, fontSize: 13 }}>
            {t("account.password")}
            <input type="password" value={password} onChange={e => setPassword(e.target.value)} autoComplete="current-password" />
            <span style={{ fontSize: 12, color: "var(--t4)" }}>{t("account.passwordHint")}</span>
          </label>
          {error && <div role="alert" style={{ color: "var(--red)", fontSize: 13 }}>{error}</div>}
          <button type="submit" className="g-btn g-btn--danger" disabled={!emailMatches || busy}>
            {busy ? t("account.deleting") : t("account.deleteButton")}
          </button>
        </form>
      </details>
    </div>
  );
}
