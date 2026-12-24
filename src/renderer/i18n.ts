import careersEn from "./locales/en/careers.json";
import careersAr from "./locales/ar/careers.json";
import i18next from "i18next";
import { initReactI18next } from "react-i18next";

import commonEn from "./locales/en/common.json";
import commonAr from "./locales/ar/common.json";
import homeEn from "./locales/en/home.json";
import homeAr from "./locales/ar/home.json";
import settingsEn from "./locales/en/settings.json";
import settingsAr from "./locales/ar/settings.json";
import authEn from "./locales/en/auth.json";
import authAr from "./locales/ar/auth.json";
import socialEn from "./locales/en/social.json";
import socialAr from "./locales/ar/social.json";
import organizationsEn from "./locales/en/organizations.json";
import organizationsAr from "./locales/ar/organizations.json";
import sandboxEn from "./locales/en/sandbox.json";
import sandboxAr from "./locales/ar/sandbox.json";
import pluginsEn from "./locales/en/plugins.json";
import pluginsAr from "./locales/ar/plugins.json";
import automationEn from "./locales/en/automation.json";
import automationAr from "./locales/ar/automation.json";
import marketplaceEn from "./locales/en/marketplace.json";
import marketplaceAr from "./locales/ar/marketplace.json";
import aiRoutingEn from "./locales/en/aiRouting.json";
import aiRoutingAr from "./locales/ar/aiRouting.json";
import observabilityEn from "./locales/en/observability.json";
import observabilityAr from "./locales/ar/observability.json";
import aiEn from "./locales/en/ai.json";
import aiAr from "./locales/ar/ai.json";
import designStudioEn from "./locales/en/designStudio.json";
import designStudioAr from "./locales/ar/designStudio.json";
import teamsEn from "./locales/en/teams.json";
import teamsAr from "./locales/ar/teams.json";
import billingEn from "./locales/en/billing.json";
import billingAr from "./locales/ar/billing.json";
import agentosEn from "./locales/en/agentos.json";
import agentosAr from "./locales/ar/agentos.json";
import devEn from "./locales/en/dev.json";
import devAr from "./locales/ar/dev.json";
import appBuilderEn from "./locales/en/appBuilder.json";
import appBuilderAr from "./locales/ar/appBuilder.json";
import runsEn from "./locales/en/runs.json";
import runsAr from "./locales/ar/runs.json";
import integrationsEn from "./locales/en/integrations.json";
import integrationsAr from "./locales/ar/integrations.json";
import trainingStudioEn from "./locales/en/trainingStudio.json";
import trainingStudioAr from "./locales/ar/trainingStudio.json";
import landingEn from "./locales/en/landing.json";
import landingAr from "./locales/ar/landing.json";
import devicesEn from "./locales/en/devices.json";
import devicesAr from "./locales/ar/devices.json";
import discoverEn from "./locales/en/discover.json";
import discoverAr from "./locales/ar/discover.json";
import feedEn from "./locales/en/feed.json";
import feedAr from "./locales/ar/feed.json";
import leadsEn from "./locales/en/leads.json";
import leadsAr from "./locales/ar/leads.json";
import saasFactoryEn from "./locales/en/saas-factory.json";
import saasFactoryAr from "./locales/ar/saas-factory.json";
import videoStudioEn from "./locales/en/videoStudio.json";
import videoStudioAr from "./locales/ar/videoStudio.json";
import businessLabEn from "./locales/en/businessLab.json";
import businessLabAr from "./locales/ar/businessLab.json";

void i18next.use(initReactI18next).init({
  resources: {
    en: {
      common: commonEn, home: homeEn, settings: settingsEn, auth: authEn, social: socialEn,
      organizations: organizationsEn, sandbox: sandboxEn, plugins: pluginsEn, automation: automationEn,
      marketplace: marketplaceEn, aiRouting: aiRoutingEn, observability: observabilityEn, ai: aiEn,
      designStudio: designStudioEn, teams: teamsEn, billing: billingEn, agentos: agentosEn, dev: devEn,
      appBuilder: appBuilderEn, runs: runsEn, integrations: integrationsEn,
      trainingStudio: trainingStudioEn, landing: landingEn, devices: devicesEn,
      discover: discoverEn,
      feed: feedEn,
      careers: careersEn,
      leads: leadsEn,
      "saas-factory": saasFactoryEn,
      videoStudio: videoStudioEn,
      businessLab: businessLabEn,
    },
    ar: {
      common: commonAr, home: homeAr, settings: settingsAr, auth: authAr, social: socialAr,
      organizations: organizationsAr, sandbox: sandboxAr, plugins: pluginsAr, automation: automationAr,
      marketplace: marketplaceAr, aiRouting: aiRoutingAr, observability: observabilityAr, ai: aiAr,
      designStudio: designStudioAr, teams: teamsAr, billing: billingAr, agentos: agentosAr, dev: devAr,
      appBuilder: appBuilderAr, runs: runsAr, integrations: integrationsAr,
      trainingStudio: trainingStudioAr, landing: landingAr, devices: devicesAr,
      discover: discoverAr,
      feed: feedAr,
      careers: careersAr,
      leads: leadsAr,
      "saas-factory": saasFactoryAr,
      videoStudio: videoStudioAr,
      businessLab: businessLabAr,
    },
  },
  lng: "en",
  fallbackLng: "en",
  defaultNS: "common",
  ns: [
    "common", "home", "settings", "auth", "social", "organizations", "sandbox", "plugins",
    "automation", "marketplace", "aiRouting", "observability", "ai", "designStudio", "teams", "billing", "agentos", "dev",
    "appBuilder", "runs", "integrations", "trainingStudio", "landing", "devices",
    "careers", "discover", "feed", "leads", "saas-factory", "videoStudio", "businessLab",
  ],
  interpolation: { escapeValue: false },
  returnEmptyString: false,
});

export default i18next;
