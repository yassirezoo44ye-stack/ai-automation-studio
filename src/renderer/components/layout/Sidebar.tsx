import { useTranslation } from "react-i18next";
import { useAppContext } from "../../contexts/app";
import { useAuth } from "../../contexts/AuthContext";
import { useOrg } from "../../contexts/OrgContext";
import { useLangContext } from "../../contexts/lang";
import { motion } from "framer-motion";
import { Icons } from "../../icons";
import type { Page } from "../../types";

type NavItem = { id: Page; navKey: string; icon: keyof typeof Icons };


/**
 * Pro Max rail: daily destinations as icon + short label; "New project" is
 * the one create button at the top; specialist workspaces live in More.
 * Settings and the account menu sit at the bottom.
 */
const RAIL_ITEMS: NavItem[] = [
  { id: "home", navKey: "home", icon: "home" },
  { id: "ai", navKey: "ai", icon: "ai" },
  { id: "leads", navKey: "leads", icon: "leads" },
  { id: "automation", navKey: "automation", icon: "automation" },
];

const MORE_ITEMS: NavItem[] = [
  { id: "feed", navKey: "feed", icon: "feed" },
  { id: "careers", navKey: "careers", icon: "careers" },
  { id: "devices", navKey: "devices", icon: "devices" },
  { id: "discover", navKey: "discover", icon: "discover" },
  { id: "study-library", navKey: "studyLibrary", icon: "discover" },
  { id: "teams", navKey: "teams", icon: "teams" },
  { id: "billing", navKey: "billing", icon: "billing" },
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

function PlusIcon() {
  return (
    <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden="true">
      <path d="M12 5v14M5 12h14"/>
    </svg>
  );
}

function MoreIcon() {
  return (
    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
      <circle cx="5" cy="12" r="1.4"/><circle cx="12" cy="12" r="1.4"/><circle cx="19" cy="12" r="1.4"/>
    </svg>
  );
}

function ThemeIcon({ dark }: { dark: boolean }) {
  return dark ? (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>
    </svg>
  ) : (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/>
    </svg>
  );
}

function FlowMark() {
  return (
    <div className="rail__brand" aria-hidden="true">
      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="white" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
        <path d="M13 2L3 14h9l-1 8 10-12h-9l1-8z"/>
      </svg>
    </div>
  );
}

interface SidebarProps {
  mobileOpen?: boolean;
  onMobileClose?: () => void;
}

export function Sidebar({ mobileOpen, onMobileClose }: SidebarProps) {
  const { t } = useTranslation("common");
  const { page, setPage, sidebarCollapsed, theme, toggleTheme } = useAppContext();
  const { user, logout } = useAuth();
  const { orgs, currentOrgId, setCurrentOrgId } = useOrg();
  const { lang, toggleLang } = useLangContext();

  const handleNav = (id: Page) => {
    setPage(id);
    onMobileClose?.();
  };

  // User initials for avatar
  const userInitials = user?.email
    ? user.email.substring(0, 2).toUpperCase()
    : "FL";

  const TAB_IDS: Page[] = ["home", "ai", "leads"];
  const railItem = (item: NavItem, inMenu = false) => {
    const Icon = Icons[item.icon];
    const active = page === item.id;
    const label = t(`sidebar.nav.${item.navKey}`);
    const short = inMenu ? label : t(`sidebar.short.${item.navKey}`, { defaultValue: label });
    return (
      <button
        key={item.id}
        className={`sidebar__item ${inMenu ? "rail__menu-item" : "rail__item"} ${TAB_IDS.includes(item.id) ? "rail__item--tab" : ""} ${active ? "sidebar__item--active" : ""}`}
        onClick={() => handleNav(item.id)}
        aria-current={active ? "page" : undefined}
        title={label}
      >
        {active && !inMenu && (
          <motion.span
            layoutId="sidebar-active-pill"
            className="sidebar__pill"
            transition={{ type: "spring", stiffness: 500, damping: 36 }}
          />
        )}
        <span className="sidebar__icon" aria-hidden="true"><Icon /></span>
        <span className="sidebar__label">{short}</span>
      </button>
    );
  };

  const moreActive = MORE_ITEMS.some(item => item.id === page);

  return (
    <>
      {mobileOpen && (
        <div className="sidebar-backdrop" onClick={onMobileClose} aria-hidden="true" />
      )}
      <aside
        className={`sidebar rail ${sidebarCollapsed ? "rail--compact" : ""} ${mobileOpen ? "sidebar--open" : ""}`}
        role="navigation"
        aria-label={t("sidebar.mainNav")}
      >
        <FlowMark />

        {/* Phones: the menu is its own full screen, not a drawer over the page */}
        <div className="rail__sheet-head">
          <h2 className="rail__sheet-title">{t("actions.more")}</h2>
          <button className="rail__sheet-close" onClick={onMobileClose} aria-label={t("actions.close", { defaultValue: "Close" })}>
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12"/></svg>
          </button>
        </div>

        {/* The one create action for the whole app */}
        <button
          className="rail__create"
          onClick={() => handleNav("new-project")}
          aria-label={t("sidebar.nav.newProject")}
          title={t("sidebar.nav.newProject")}
          aria-current={page === "new-project" ? "page" : undefined}
        >
          <PlusIcon />
          <span className="rail__create-label">{t("sidebar.nav.newProject")}</span>
        </button>

        <div className="sidebar__nav rail__nav">
          {RAIL_ITEMS.map(item => railItem(item))}

          <details key={`more-${page}`} className="rail__more" open={moreActive || !!mobileOpen}>
            <summary
              className={`sidebar__item rail__item ${moreActive ? "sidebar__item--active" : ""}`}
              title={t("actions.more")}
            >
              <span className="sidebar__icon" aria-hidden="true"><MoreIcon /></span>
              <span className="sidebar__label">{t("actions.more")}</span>
            </summary>
            <div className="rail__menu">
              {MORE_ITEMS.map(item => railItem(item, true))}
            </div>
          </details>
        </div>

        <div className="rail__footer">
          {railItem({ id: "settings", navKey: "settings", icon: "settings" })}

          {/* Account menu: workspace, language, theme, sign out */}
          {user && (
            <details className="rail__account" open={mobileOpen ? true : undefined}>
              <summary className="rail__avatar" title={user.email} aria-label={t("sidebar.account", { defaultValue: "Account" })}>
                {userInitials}
              </summary>
              <div className="rail__menu rail__menu--account">
                <div className="rail__menu-email">{user.email}</div>
                {orgs.length > 1 && (
                  <select
                    className="g-input rail__org"
                    value={currentOrgId ?? ""}
                    onChange={e => setCurrentOrgId(e.target.value || null)}
                    aria-label={t("sidebar.selectOrg")}
                  >
                    {orgs.map(o => <option key={o.id} value={o.id}>{o.name}</option>)}
                  </select>
                )}
                <button
                  className="sidebar__item rail__menu-item"
                  onClick={toggleLang}
                  title={lang === "en" ? t("sidebar.switchToArabic") : t("sidebar.switchToEnglish")}
                >
                  <span className="sidebar__icon" aria-hidden="true"><GlobeIcon /></span>
                  <span className="sidebar__label">{lang === "en" ? "العربية" : "English"}</span>
                </button>
                <button
                  className="sidebar__item rail__menu-item"
                  onClick={toggleTheme}
                >
                  <span className="sidebar__icon" aria-hidden="true"><ThemeIcon dark={theme === "dark"} /></span>
                  <span className="sidebar__label">{theme === "dark" ? t("sidebar.switchToLight") : t("sidebar.switchToDark")}</span>
                </button>
                <button
                  className="sidebar__item rail__menu-item rail__menu-item--danger"
                  onClick={() => void logout()}
                  title={t("sidebar.signOutTitle", { email: user.email })}
                >
                  <span className="sidebar__icon" aria-hidden="true"><SignOutIcon /></span>
                  <span className="sidebar__label">{t("sidebar.signOut")}</span>
                </button>
              </div>
            </details>
          )}
        </div>
      </aside>
    </>
  );
}
