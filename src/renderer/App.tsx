import { VerifyEmailPage } from "./features/auth/VerifyEmailPage";
import { lazy, Suspense, useState } from "react";
import { useTranslation } from "react-i18next";
import { AuthProvider, useAuth } from "./contexts/AuthContext";
import { OrgProvider }   from "./contexts/OrgContext";
import { AppProvider }   from "./contexts/AppContext";
import { LangProvider }  from "./contexts/LangContext";
import { ToastProvider } from "./contexts/ToastContext";
import { NotificationProvider } from "./contexts/NotificationContext";
import { CopilotProvider } from "./contexts/CopilotContext";
import { AppLayout }     from "./components/layout/AppLayout";
import { AuthPage }      from "./features/auth/AuthPage";
import { LandingPage }   from "./features/landing/LandingPage";
import { LoadingSpinner } from "./shared/ui/LoadingSpinner";
import { LegalPage, legalDocFromPath } from "./features/legal";
import { initialAuthView } from "./features/auth/safeRedirect";
import "./design-system.css";


// Keep Render free tier awake
const API = (import.meta.env.VITE_API_URL ?? "").replace(/\/+$/, "");
setInterval(() => fetch(`${API}/health`).catch(() => {}), 14 * 60 * 1000);

type AuthView = "landing" | "login" | "register";
const StudyLibraryPage = lazy(() => import("./features/study-library/StudyLibraryPage").then(m => ({ default: m.StudyLibraryPage })));

function AppInner() {
  const { user, loading, bootstrapError, pendingMfaChallenge, oauthError } = useAuth();
  const [authView, setAuthView] = useState<AuthView>(() => initialAuthView(window.location.pathname));
  const { t } = useTranslation("common");

  if (window.location.pathname === "/verify-email") {
    return <VerifyEmailPage onSignIn={() => {
      window.history.replaceState(null, "", "/");
      setAuthView("login");
    }} />;
  }

  // Deep-link routing is handled by AppContext (URL ↔ page sync).
  // The OAuth callback and reset-password paths are handled by AuthContext
  // and AuthPage respectively — no URL manipulation needed here.

  // Policies are public and must open for everyone, signed in or not (they
  // are linked from sign-up, checkout and OAuth consent screens).
  const legalDoc = legalDocFromPath(window.location.pathname);
  if (legalDoc) {
    return <LegalPage doc={legalDoc} />;
  }

  if (loading) {
    return <LoadingSpinner fullPage label={t("boot.starting")} />;
  }

  if (bootstrapError) {
    return (
      <div style={{
        display: "flex", alignItems: "center", justifyContent: "center",
        height: "100vh", background: "var(--bg-base)", color: "var(--t3)",
        fontFamily: "system-ui, sans-serif",
      }}>
        <div style={{ textAlign: "center", maxWidth: 360 }}>
          <div style={{ fontSize: 36, marginBottom: 12 }}>⚠️</div>
          <p style={{ fontSize: 15, color: "var(--t1)", marginBottom: 8 }}>{t("boot.connectionError")}</p>
          <p style={{ fontSize: 13, marginBottom: 20 }}>{bootstrapError}</p>
          <button
            onClick={() => window.location.reload()}
            style={{ padding: "9px 20px", borderRadius: 8, border: "none", background: "var(--accent)", color: "var(--on-accent)", cursor: "pointer", fontSize: 14 }}
          >
            {t("boot.retry")}
          </button>
        </div>
      </div>
    );
  }

  // Authenticated — render the full app
  if (user) {
    return (
      <ToastProvider>
        <OrgProvider>
          <AppProvider>
            <NotificationProvider>
              <CopilotProvider>
                <AppLayout />
              </CopilotProvider>
            </NotificationProvider>
          </AppProvider>
        </OrgProvider>
      </ToastProvider>
    );
  }

  // OAuth callback returned mfa_required — show the MFA challenge screen directly.
  if (pendingMfaChallenge) {
    return <AuthPage initialTab="mfa" onBack={undefined} />;
  }

  // Not authenticated — show landing page or auth form
  if (authView === "landing" && window.location.pathname === "/study-library") {
    return <main className="study-library-public" aria-label="مكتبة الملخصات التعليمية"><Suspense fallback={<LoadingSpinner fullPage label="تحميل المكتبة…" />}><StudyLibraryPage onSignIn={() => setAuthView("login")} /></Suspense></main>;
  }

  if (authView === "landing" && !oauthError) {
    return (
      <LandingPage
        onSignIn={() => setAuthView("login")}
        onSignUp={() => setAuthView("register")}
      />
    );
  }

  // Login or register
  return (
    <AuthPage
      initialTab={authView === "register" ? "register" : "login"}
      onBack={() => setAuthView("landing")}
    />
  );
}

export default function App() {
  return (
    <LangProvider>
      <AuthProvider>
        <AppInner />
      </AuthProvider>
    </LangProvider>
  );
}
