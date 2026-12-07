import { useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { GoldButton } from "../../shared/ui/gold";

const API = (import.meta.env.VITE_API_URL ?? "").replace(/\/+$/, "");

export function VerifyEmailPage({ onSignIn }: { onSignIn: () => void }) {
  const { t } = useTranslation("auth");
  const [token] = useState(() => new URLSearchParams(window.location.search).get("token") ?? "");
  const [state, setState] = useState<"ready" | "sending" | "done" | "invalid" | "unavailable">(
    /^[A-Za-z0-9_-]{43}$/.test(token) ? "ready" : "invalid",
  );
  const pending = useRef(false);
  async function verify() {
    if (pending.current || (state !== "ready" && state !== "unavailable")) return;
    pending.current = true;
    setState("sending");
    try {
      const result = await fetch(`${API}/api/auth/verify-email/${encodeURIComponent(token)}`, {
        cache: "no-store",
        referrerPolicy: "no-referrer",
      });
      if (result.ok) {
        window.history.replaceState(null, "", "/verify-email");
        setState("done");
      } else {
        setState(result.status === 400 ? "invalid" : "unavailable");
      }
    } catch {
      setState("unavailable");
    } finally {
      pending.current = false;
    }
  }
  return (
    <main style={{ minHeight: "100%", display: "grid", placeItems: "center", padding: 20, color: "var(--t1)" }}>
      <section aria-labelledby="verify-title" style={{ maxWidth: 430, width: "100%", background: "var(--bg-elevated)", padding: 24, borderRadius: 16 }}>
        <h1 id="verify-title">{t("verify.pageTitle")}</h1>
        <p role={state === "invalid" || state === "unavailable" ? "alert" : "status"} style={{ margin: "12px 0" }}>
          {t(`verify.state.${state}`)}
        </p>
        <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
          {(state === "ready" || state === "sending" || state === "unavailable") &&
            <GoldButton disabled={state === "sending"} onClick={() => void verify()}>{t("verify.confirm")}</GoldButton>}
          <GoldButton variant={state === "done" ? "primary" : "ghost"} onClick={onSignIn}>{t("verify.goToSignIn")}</GoldButton>
        </div>
      </section>
    </main>
  );
}
