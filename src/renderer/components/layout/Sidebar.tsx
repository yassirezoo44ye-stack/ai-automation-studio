import { useEffect, useRef } from "react";
import BrandMark from "../../BrandMark";
import { BrandWordmark } from "../../BrandWordmark";
import { BRAND_NAME } from "../../brand";
import { useTranslation } from "react-i18next";
import { useAppContext } from "../../contexts/app";
import { useAuth } from "../../contexts/AuthContext";
import { useOrg } from "../../contexts/OrgContext";
import { useLangContext } from "../../contexts/lang";
import { motion, useReducedMotion } from "framer-motion";
import { Icons } from "../../icons";
import type { Page } from "../../types";

type NavItem = { id: Page; navKey: string; icon: keyof typeof Icons };


/** Daily destinations stay visible; specialist workspaces remain in More. */
const NAV_GROUPS: { groupKey: string; showLabel: boolean; showSep: boolean; items: NavItem[] }[] = [
  { groupKey: "main", showLabel: false, showSep: false, items: [
    { id: "home", navKey: "home", icon: "home" },
    { id: "ai", navKey: "ai", icon: "ai" },
    { id: "new-project", navKey: "newProject", icon: "new-project" },
    { id: "leads", navKey: "leads", icon: "leads" },
    { id: "automation", navKey: "automation", icon: "automation" },
    { id: "settings", navKey: "settings", icon: "settings" },
  ] },
  { groupKey: "more", showLabel: false, showSep: false, items: [
    { id: "feed", navKey: "feed", icon: "feed" },
    { id: "careers", navKey: "careers", icon: "careers" },
    { id: "workforce", navKey: "workforce", icon: "careers" },
    { id: "devices", navKey: "devices", icon: "devices" },
    { id: "discover", navKey: "discover", icon: "discover" },
    { id: "study-library", navKey: "studyLibrary", icon: "discover" },
    { id: "teams", navKey: "teams", icon: "teams" },
    { id: "billing", navKey: "billing", icon: "billing" },
  ] },
];

function GlobeIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
      <circle cx="12" cy="12" r="10"/>
      <line x1="2" y1="12" x2="22" y2="12"/>
      <path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/>
    </svg>
  );
}

function SignOutIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
      <path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/>
      <polyline points="16 17 21 12 16 7"/>
      <line x1="21" y1="12" x2="9" y2="12"/>
    </svg>
  );
}

function CollapseIcon({ collapsed }: { collapsed: boolean }) {
  return (
    <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
      {collapsed ? <polyline points="9 18 15 12 9 6" /> : <polyline points="15 18 9 12 15 6" />}
    </svg>
  );
}

/** One lockup in both layouts; CSS keeps its glyph visible when compact. */
function FlowLogo() {
  const { t } = useTranslation("common");
  return (
    <div className="sidebar__branding">
      <BrandMark size={30} label={BRAND_NAME} />
      <div className="sidebar__label" aria-hidden="true">
        <BrandWordmark />
        <div className="sidebar__tagline">{t("sidebar.tagline")}</div>
      </div>
    </div>
  );
}

interface SidebarProps {
  mobileOpen?: boolean;
  onMobileClose?: () => void;
  onMobileNavigate?: () => void;
}

export function Sidebar({ mobileOpen, onMobileClose, onMobileNavigate }: SidebarProps) {
  const { t } = useTranslation("common");
  const { page, setPage, sidebarCollapsed, setSidebarCollapsed } = useAppContext();
  const { user, logout } = useAuth();
  const { orgs, currentOrg, currentOrgId, setCurrentOrgId } = useOrg();
  const { lang, toggleLang } = useLangContext();
  const reduceMotion = useReducedMotion();
  const drawer = useRef<HTMLElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    const panel = drawer.current;
    if (!mobileOpen || !panel) return;
    const frame = requestAnimationFrame(() => closeButton.current?.focus({ preventScroll: true }));
    const keepFocusInDrawer = (event: KeyboardEvent) => {
      if (event.key !== "Tab" || !closeButton.current?.getClientRects().length) return;
      const controls = Array.from(panel.querySelectorAll<HTMLElement>(
        "button:not(:disabled), select:not(:disabled), summary",
      )).filter(control => control.getClientRects().length > 0);
      const first = controls[0], last = controls[controls.length - 1];
      if ((event.shiftKey && event.target === first) || (!event.shiftKey && event.target === last)) {
        event.preventDefault();
        (event.shiftKey ? last : first)?.focus();
      }
    };
    panel.addEventListener("keydown", keepFocusInDrawer);
    return () => {
      cancelAnimationFrame(frame);
      panel.removeEventListener("keydown", keepFocusInDrawer);
    };
  }, [mobileOpen]);

  const handleNav = (id: Page) => {
    setPage(id);
    if (mobileOpen) onMobileNavigate?.();
  };

  // User initials for avatar
  const userInitials = user?.email
    ? user.email.substring(0, 2).toUpperCase()
    : "FL";

  return (
    <>
      {mobileOpen && (
        <div className="sidebar-backdrop" onClick={onMobileClose} aria-hidden="true" />
      )}
      <aside
        className={`sidebar ${sidebarCollapsed ? "sidebar--collapsed" : ""} ${mobileOpen ? "sidebar--open" : ""}`}
        id="workspace-sidebar"
        ref={drawer}
      >
        {/* Logo area */}
        <FlowLogo />
        <button ref={closeButton} type="button" className="sidebar__close" onClick={onMobileClose} aria-label={t("appLayout.closeNavMenu")}>
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
            <path d="m6 6 12 12M18 6 6 18" />
          </svg>
        </button>

        {/* Collapse toggle */}
        <button
          type="button"
          className="sidebar__toggle"
          onClick={() => setSidebarCollapsed(v => !v)}
          aria-label={sidebarCollapsed ? t("sidebar.expand") : t("sidebar.collapse")}
          title={sidebarCollapsed ? t("sidebar.expand") : t("sidebar.collapse")}
        >
          <CollapseIcon collapsed={sidebarCollapsed} />
        </button>

        {/* Surface the active organization beside the switcher, not in every page title. */}
        {orgs.length > 1 ? (
          <div className="sidebar__organization">
            <select
              className="sidebar__org-select"
              value={currentOrgId ?? ""}
              onChange={e => setCurrentOrgId(e.target.value || null)}
              aria-label={t("sidebar.selectOrg")}
              title={currentOrg?.name ?? t("sidebar.selectOrg")}
            >
              {!currentOrgId && <option value="" disabled>{t("sidebar.selectOrg")}</option>}
              {orgs.map(o => <option key={o.id} value={o.id}>{o.name}</option>)}
            </select>
          </div>
        ) : currentOrg && (
          <div className="sidebar__organization sidebar__org-readonly" title={currentOrg.name}>
            <span aria-hidden="true" className="sidebar__icon"><Icons.teams /></span>
            <span className="sidebar__label">{currentOrg.name}</span>
          </div>
        )}

        {/* Navigation */}
        <nav className="sidebar__nav" aria-label={t("sidebar.mainNav")}>
          {NAV_GROUPS.map(group => {
            const content = (
            <div key={group.groupKey}>
              {/* Group separator */}
              {group.showSep && <div className="sidebar__sep" aria-hidden="true" />}

              {/* Group label */}
              {group.showLabel && !sidebarCollapsed && (
                <div className="sidebar__group-label">
                  {t(`sidebar.groups.${group.groupKey}`)}
                </div>
              )}

              <div className="sidebar__group" style={{ marginBottom: 0 }}>
                {group.items.map(item => {
                  const Icon = Icons[item.icon];
                  const active = page === item.id;
                  const label = t(`sidebar.nav.${item.navKey}`);
                  return (
                    <button
                      key={item.id}
                      type="button"
                      className={`sidebar__item ${active ? "sidebar__item--active" : ""}`}
                      onClick={() => handleNav(item.id)}
                      aria-current={active ? "page" : undefined}
                      title={label}
                      aria-label={label}
                    >
                      {active && (
                        <motion.span
                          layoutId={reduceMotion ? undefined : "sidebar-active-pill"}
                          className="sidebar__pill"
                          transition={{ type: "spring", stiffness: 500, damping: 36 }}
                        />
                      )}
                      <span className="sidebar__icon" aria-hidden="true">
                        <Icon />
                      </span>
                      <span className="sidebar__label">{label}</span>
                    </button>
                  );
                })}
              </div>
            </div>
          );
            return group.groupKey === "more" ? (
              <details key={`more-${page}`} open={group.items.some(item => item.id === page)}>
                <summary className="sidebar__item" title={t("actions.more")} aria-label={t("actions.more")}>
                  <span className="sidebar__icon" aria-hidden="true">⋯</span>
                  <span className="sidebar__label">{t("actions.more")}</span>
                </summary>
                {content}
              </details>
            ) : content;
          })}
        </nav>

        {/* Footer */}
        <div className="sidebar__user-footer">
          {/* Lang toggle */}
          <button
            type="button"
            className="sidebar__item"
            onClick={toggleLang}
            title={lang === "en" ? t("sidebar.switchToArabic") : t("sidebar.switchToEnglish")}
            aria-label={lang === "en" ? t("sidebar.switchToArabic") : t("sidebar.switchToEnglish")}
          >
            <span className="sidebar__icon" aria-hidden="true"><GlobeIcon /></span>
            <span className="sidebar__label">{lang === "en" ? "العربية" : "English"}</span>
          </button>

          {/* User info + logout */}
          {user && (
            <button
              type="button"
              className="sidebar__item"
              onClick={() => void logout()}
              title={t("sidebar.signOutTitle", { email: user.email })}
              aria-label={t("sidebar.signOut")}
            >
              <span className="sidebar__avatar" aria-hidden="true">{userInitials}</span>
              <span className="sidebar__label sidebar__account-email">{user.email}</span>
              <span className="sidebar__signout-icon" aria-hidden="true"><SignOutIcon /></span>
            </button>
          )}
        </div>
      </aside>
    </>
  );
}
