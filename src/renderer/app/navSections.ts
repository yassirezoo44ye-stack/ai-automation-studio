import type { Page } from "../types";
import type { Icons } from "../icons";

/**
 * The sidebar shows four sections. Every page keeps its own URL and lives in
 * exactly one place: a section (shown as tabs above the page), "More", or the
 * admin-only list reached from the command palette. Nothing is removed.
 */
export type SectionId = "home" | "automation" | "customers" | "settings";

export interface NavSection {
  id: SectionId;
  /** i18n key under sidebar.* for the section's label */
  labelKey: string;
  icon: keyof typeof Icons;
  /** First page is where the sidebar button goes. */
  pages: { id: Page; navKey: string }[];
}

export const NAV_SECTIONS: NavSection[] = [
  { id: "home", labelKey: "nav.home", icon: "home", pages: [
    { id: "home", navKey: "home" },
    { id: "new-project", navKey: "newProject" },
    { id: "ai", navKey: "ai" },
    { id: "app-builder", navKey: "appBuilder" },
    { id: "saas-factory", navKey: "saasFactory" },
    { id: "business-lab", navKey: "businessLab" },
    { id: "design", navKey: "design" },
    { id: "video-studio", navKey: "videoStudio" },
    { id: "dev", navKey: "dev" },
  ] },
  { id: "automation", labelKey: "nav.automation", icon: "automation", pages: [
    { id: "automation", navKey: "automation" },
    { id: "runs", navKey: "runs" },
    { id: "agentos", navKey: "agentos" },
    { id: "sandbox", navKey: "sandbox" },
  ] },
  { id: "customers", labelKey: "sections.customers", icon: "leads", pages: [
    { id: "leads", navKey: "leads" },
    { id: "social", navKey: "social" },
  ] },
  { id: "settings", labelKey: "nav.settings", icon: "settings", pages: [
    { id: "settings", navKey: "settings" },
    { id: "organizations", navKey: "organizations" },
    { id: "teams", navKey: "teams" },
    { id: "billing", navKey: "billing" },
    { id: "integrations", navKey: "integrations" },
    { id: "plugins", navKey: "plugins" },
    { id: "devices", navKey: "devices" },
  ] },
];

/** Specialist products, one click away under "More". */
export const MORE_PAGES: { id: Page; navKey: string; icon: keyof typeof Icons }[] = [
  { id: "discover", navKey: "discover", icon: "discover" },
  { id: "marketplace", navKey: "marketplace", icon: "discover" },
  { id: "feed", navKey: "feed", icon: "feed" },
  { id: "study-library", navKey: "studyLibrary", icon: "discover" },
  { id: "careers", navKey: "careers", icon: "careers" },
  { id: "training", navKey: "trainingStudio", icon: "ai" },
];

/** Operator pages: not in the sidebar, still reachable by URL and the command palette. */
export const ADMIN_PAGES: Page[] = ["observability", "ai-routing"];

export function sectionOf(page: Page): NavSection | undefined {
  return NAV_SECTIONS.find(s => s.pages.some(p => p.id === page));
}
