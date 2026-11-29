import { lazy, Suspense } from "react";
import { useTranslation } from "react-i18next";
import { useCopilot } from "../../../contexts/copilot";

// Loaded on first open: the panel pulls in react-markdown (~39 KB gzipped),
// which the landing page and every first paint used to download up front.
const CopilotPanel = lazy(() => import("./CopilotPanel").then(m => ({ default: m.CopilotPanel })));

function SparkleIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z"/>
    </svg>
  );
}

/**
 * Top-bar toggle for the assistant. The assistant used to be a floating
 * button over the page's bottom corner, where it covered content and
 * buttons; it now opens as a docked side panel (CopilotDock).
 */
export function CopilotButton() {
  const { open, setOpen } = useCopilot();
  const { t } = useTranslation("common");

  return (
    <button
      type="button"
      className={`flow-topbar__btn flow-topbar__assistant ${open ? "flow-topbar__assistant--open" : ""}`}
      onClick={() => setOpen(!open)}
      aria-label={open ? t("copilot.close") : t("copilot.open")}
      aria-expanded={open}
      aria-controls="copilot-dock"
      title={t("copilot.title")}
    >
      <SparkleIcon />
    </button>
  );
}

/** The assistant panel, docked beside the page (a full-screen sheet on phones). */
export function CopilotDock() {
  const { open } = useCopilot();
  if (!open) return null;
  return (
    <aside id="copilot-dock" className="copilot-dock">
      <Suspense fallback={null}><CopilotPanel /></Suspense>
    </aside>
  );
}
