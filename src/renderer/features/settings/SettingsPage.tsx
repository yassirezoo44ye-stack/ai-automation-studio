import { WorkspaceDetails } from "../../shared/ui/WorkspaceDetails";
import { useState, useEffect, useCallback, useRef } from "react";
import { useTranslation } from "react-i18next";
import { apiFetch, parseJSON, APIError } from "../../utils/api";
import { useAppContext } from "../../contexts/app";
import { useLangContext } from "../../contexts/lang";
import { useOrg } from "../../contexts/OrgContext";
import { S } from "../../styles/theme";
import { GlassCard } from "../../shared/ui/gold";
import BrandMark from "../../BrandMark";
import { BrandWordmark } from "../../BrandWordmark";
import { loadPrefs, savePrefs, type UserPrefs } from "../../shared/utils/preferences";
import { copyText } from "../../shared/utils/clipboard";
import { AccountTab } from "./AccountTab";
import { AccountSecurityTab } from "./AccountSecurityTab";

const codeStyle: React.CSSProperties = {
  background: "var(--accent-dim)", padding: "2px 8px",
  borderRadius: 6, fontSize: 12, color: "var(--accent-2)",
  fontFamily: "var(--font-mono)",
};

type SettingsTab = "account" | "system" | "ai" | "appearance" | "about" | "apiKeys";

interface RuntimeInfo { available?: boolean; version?: string | null }

interface OrgApiKey {
  key_id: string;
  name: string;
  scopes: string[];
  organization_id: string;
  expires_at: string | null;
}

interface CreatedKey {
  api_key: string;
  key_id: string;
  name: string;
  scopes: string[];
}

// Scopes supported by /api/orgs/{org_id}/api-keys (admin excluded — requires ADMIN_EMAILS on backend)
const SCOPE_DEFS = [
  { id: "read",        labelKey: "apiKeys.scope_read" },
  { id: "write",       labelKey: "apiKeys.scope_write" },
  { id: "ai",          labelKey: "apiKeys.scope_ai" },
  { id: "agents",      labelKey: "apiKeys.scope_agents" },
  { id: "marketplace", labelKey: "apiKeys.scope_marketplace" },
] as const;

function ApiKeysTab({ orgId }: { orgId: string | null }) {
  const { t } = useTranslation("settings");
  const [keys,           setKeys]          = useState<OrgApiKey[]>([]);
  const [loading,        setLoading]       = useState(true);
  const [error,          setError]         = useState<string | null>(null);
  const [creating,       setCreating]      = useState(false);
  const [newKeyName,     setNewKeyName]    = useState("");
  const [selectedScopes, setSelectedScopes] = useState<string[]>(["read", "write"]);
  const [createdKey,     setCreatedKey]    = useState<CreatedKey | null>(null);
  const [copied,         setCopied]        = useState(false);
  const [copyFailed,     setCopyFailed]    = useState(false);
  const [revoking,       setRevoking]      = useState<string | null>(null);
  const [confirmRevoke,  setConfirmRevoke] = useState<string | null>(null);

  const loadKeys = useCallback(async () => {
    if (!orgId) return;
    setError(null);
    try {
      const res = await apiFetch(`/api/orgs/${orgId}/api-keys`);
      const data = await parseJSON<{ keys: OrgApiKey[] }>(res, `/api/orgs/${orgId}/api-keys`);
      setKeys(data.keys);
    } catch (err) {
      if (err instanceof APIError && err.details.status === 403) {
        setError(t("apiKeys.errorForbidden"));
      } else if (err instanceof APIError && err.details.status === 401) {
        setError(t("apiKeys.errorUnauthorized"));
      } else {
        setError(t("apiKeys.errorLoad"));
      }
    } finally {
      setLoading(false);
    }
  }, [orgId, t]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    if (!orgId) { setLoading(false); return; }
    void loadKeys();
  }, [loadKeys, orgId]);

  async function handleCreate(e: React.FormEvent) {
    e.preventDefault();
    if (!orgId || !newKeyName.trim() || selectedScopes.length === 0) return;
    setCreating(true);
    setError(null);
    try {
      const res = await apiFetch(`/api/orgs/${orgId}/api-keys`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: newKeyName.trim(), scopes: selectedScopes }),
      });
      if (res.status === 403) { setError(t("apiKeys.errorForbidden")); return; }
      if (res.status === 401) { setError(t("apiKeys.errorUnauthorized")); return; }
      const data = await parseJSON<CreatedKey>(res, `/api/orgs/${orgId}/api-keys`);
      setCreatedKey(data);
      setNewKeyName("");
      setSelectedScopes(["read", "write"]);
      void loadKeys();
    } catch (err) {
      if (err instanceof APIError && err.details.status === 403) setError(t("apiKeys.errorForbidden"));
      else if (err instanceof APIError && err.details.status === 401) setError(t("apiKeys.errorUnauthorized"));
      else setError(t("apiKeys.errorCreate"));
    } finally {
      setCreating(false);
    }
  }

  async function handleRevoke(keyId: string) {
    if (!orgId) return;
    setRevoking(keyId);
    setConfirmRevoke(null);
    try {
      const response = await apiFetch(`/api/orgs/${orgId}/api-keys/${keyId}`, { method: "DELETE" });
      if (!response.ok) throw new Error("Key revocation rejected");
      setKeys(prev => prev.filter(k => k.key_id !== keyId));
    } catch {
      setError(t("apiKeys.errorRevoke"));
    } finally {
      setRevoking(null);
    }
  }

  function handleCopy() {
    if (!createdKey) return;
    setCopyFailed(false);
    copyText(createdKey.api_key).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    }).catch(() => {
      setCopyFailed(true);
    });
  }

  function handleDismissCreated() {
    setCreatedKey(null);
    setCopied(false);
    setCopyFailed(false);
  }

  function toggleScope(scope: string) {
    setSelectedScopes(prev =>
      prev.includes(scope) ? prev.filter(s => s !== scope) : [...prev, scope],
    );
  }

  if (!orgId) {
    return (
      <GlassCard lift={false}>
        <div style={{ fontSize: 13, color: "var(--t4)" }}>{t("apiKeys.noOrg")}</div>
      </GlassCard>
    );
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16, maxWidth: 600, animation: "slideUp .2s ease" }}>
      {error && (
        <div role="alert" style={{ padding: "10px 14px", borderRadius: 10, background: "var(--red-dim)", border: "1px solid var(--red)", fontSize: 13, color: "var(--red)" }}>
          {error}
        </div>
      )}

      {/* Created key — shown once only; dismissed on handleDismissCreated */}
      {createdKey && (
        <div role="status" style={{ padding: "14px", borderRadius: 10, background: "var(--green-dim)", border: "1px solid var(--green)" }}>
          <div style={{ fontSize: 13, fontWeight: 600, color: "var(--green)", marginBottom: 8 }}>{t("apiKeys.createdTitle")}</div>
          <div style={{ fontSize: 11, color: "var(--t4)", marginBottom: 8 }}>{t("apiKeys.createdWarning")}</div>
          <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
            <code style={{ flex: 1, fontSize: 12, background: "var(--bg-input)", padding: "8px 10px", borderRadius: 7, fontFamily: "var(--font-mono)", wordBreak: "break-all", color: "var(--t2)", border: "1px solid var(--b1)" }}>
              {createdKey.api_key}
            </code>
            <button
              onClick={handleCopy}
              style={{ flexShrink: 0, padding: "8px 14px", borderRadius: 8, border: "1px solid var(--b2)", background: "var(--bg-input)", cursor: "pointer", fontSize: 12, color: copied ? "var(--green)" : "var(--t2)", fontWeight: 500 }}
            >
              {copied ? t("apiKeys.copied") : t("apiKeys.copy")}
            </button>
          </div>
          {copyFailed && (
            <div style={{ fontSize: 11, color: "var(--t4)", marginTop: 6 }}>{t("apiKeys.copyFallback")}</div>
          )}
          <div style={{ fontSize: 11, color: "var(--t5)", marginTop: 6 }}>
            {t("apiKeys.keyId")}: <code style={{ ...codeStyle, fontSize: 11 }}>…{createdKey.key_id.slice(-8)}</code>
          </div>
          <button
            onClick={handleDismissCreated}
            style={{ marginTop: 10, fontSize: 12, color: "var(--t4)", background: "none", border: "none", cursor: "pointer", padding: 0 }}
          >
            {t("apiKeys.dismiss")}
          </button>
        </div>
      )}

      {/* Create form */}
      <div>
        <div className="section-label" style={{ marginBottom: 12 }}>{t("apiKeys.createTitle")}</div>
        <GlassCard lift={false}>
          <form onSubmit={e => void handleCreate(e)} style={{ display: "flex", flexDirection: "column", gap: 14 }}>
            <div>
              <label className="g-label" htmlFor="new-api-key-name">{t("apiKeys.nameLabel")}</label>
              <input
                id="new-api-key-name"
                className="g-input"
                type="text"
                value={newKeyName}
                onChange={e => setNewKeyName(e.target.value)}
                placeholder={t("apiKeys.namePlaceholder")}
                maxLength={120}
                required
              />
            </div>
            <div>
              <div className="g-label" style={{ display: "block", marginBottom: 8 }}>{t("apiKeys.scopes")}</div>
              <div style={{ display: "flex", flexWrap: "wrap", gap: 10 }}>
                {SCOPE_DEFS.map(s => (
                  <label
                    key={s.id}
                    style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 13, cursor: "pointer", userSelect: "none", color: selectedScopes.includes(s.id) ? "var(--t1)" : "var(--t4)" }}
                  >
                    <input
                      type="checkbox"
                      checked={selectedScopes.includes(s.id)}
                      onChange={() => toggleScope(s.id)}
                      style={{ accentColor: "var(--accent)", width: 14, height: 14, cursor: "pointer" }}
                    />
                    {t(s.labelKey)}
                  </label>
                ))}
              </div>
              {selectedScopes.length === 0 && (
                <div style={{ fontSize: 11, color: "var(--red)", marginTop: 5 }}>{t("apiKeys.scopeNoneWarning")}</div>
              )}
            </div>
            <button
              type="submit"
              disabled={creating || !newKeyName.trim() || selectedScopes.length === 0}
              style={{ alignSelf: "flex-start", padding: "8px 18px", borderRadius: 9, border: "none", background: "var(--accent)", color: "var(--on-accent)", fontSize: 13, fontWeight: 600, cursor: creating || !newKeyName.trim() || selectedScopes.length === 0 ? "not-allowed" : "pointer", opacity: creating || !newKeyName.trim() || selectedScopes.length === 0 ? 0.6 : 1 }}
            >
              {creating ? t("apiKeys.creating") : t("apiKeys.createButton")}
            </button>
          </form>
        </GlassCard>
      </div>

      {/* Existing keys list */}
      <div>
        <div className="section-label" style={{ marginBottom: 12 }}>{t("apiKeys.listTitle")}</div>
        <GlassCard lift={false}>
          {loading ? (
            <div style={{ fontSize: 13, color: "var(--t4)" }}>{t("apiKeys.loading")}</div>
          ) : keys.length === 0 ? (
            <div style={{ fontSize: 13, color: "var(--t4)" }}>{t("apiKeys.empty")}</div>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              {keys.map(key => (
                <div key={key.key_id} style={{ display: "flex", alignItems: "center", gap: 10, padding: "8px 0", borderBottom: "1px solid var(--b1)" }}>
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ fontSize: 13, fontWeight: 500, color: "var(--t2)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {key.name}
                    </div>
                    <div style={{ fontSize: 11, color: "var(--t5)", marginTop: 2 }}>
                      {key.scopes.join(", ")}
                      {key.expires_at && ` · ${t("apiKeys.expires")} ${new Date(key.expires_at).toLocaleDateString()}`}
                      {` · ${t("apiKeys.keyId")} …${key.key_id.slice(-8)}`}
                    </div>
                  </div>
                  {confirmRevoke === key.key_id ? (
                    <div style={{ display: "flex", gap: 6, alignItems: "center", flexShrink: 0 }}>
                      <span style={{ fontSize: 11, color: "var(--t4)", whiteSpace: "nowrap" }}>{t("apiKeys.revokeConfirmPrompt")}</span>
                      <button
                        onClick={() => void handleRevoke(key.key_id)}
                        disabled={revoking === key.key_id}
                        style={{ padding: "5px 10px", borderRadius: 7, border: "1px solid var(--red)", background: "var(--red-dim)", color: "var(--red)", fontSize: 12, cursor: revoking === key.key_id ? "not-allowed" : "pointer", fontWeight: 600, opacity: revoking === key.key_id ? 0.5 : 1 }}
                      >
                        {revoking === key.key_id ? "…" : t("apiKeys.revokeConfirmYes")}
                      </button>
                      <button
                        onClick={() => setConfirmRevoke(null)}
                        style={{ padding: "5px 10px", borderRadius: 7, border: "1px solid var(--b1)", background: "none", color: "var(--t3)", fontSize: 12, cursor: "pointer" }}
                      >
                        {t("apiKeys.revokeConfirmNo")}
                      </button>
                    </div>
                  ) : (
                    <button
                      onClick={() => setConfirmRevoke(key.key_id)}
                      aria-label={t("apiKeys.revoke")}
                      style={{ flexShrink: 0, padding: "5px 12px", borderRadius: 7, border: "1px solid var(--red)", background: "none", color: "var(--red)", fontSize: 12, cursor: "pointer" }}
                    >
                      {t("apiKeys.revoke")}
                    </button>
                  )}
                </div>
              ))}
            </div>
          )}
        </GlassCard>
      </div>
    </div>
  );
}

function Row({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", fontSize: 13, padding: "3px 0" }}>
      <span style={{ color: "var(--t4)", fontWeight: 500 }}>{label}</span>
      <span style={{ color: "var(--t2)", fontWeight: 500, textAlign: "right" as const }}>{value}</span>
    </div>
  );
}

export function SettingsPage() {
  const { t } = useTranslation("settings");
  const { theme, setTheme, setSidebarCollapsed } = useAppContext();
  const { lang, setLang } = useLangContext();
  const { currentOrgId } = useOrg();
  const [tab, setTab]           = useState<SettingsTab>("appearance");
  const navRef = useRef<HTMLElement>(null);
  useEffect(() => {
    navRef.current?.querySelector<HTMLElement>('[aria-pressed="true"]')?.scrollIntoView?.({ block: "nearest", inline: "nearest" });
  }, [tab, lang]);
  const [health, setHealth]     = useState<Record<string, string> | null>(null);
  const [healthErr, setHealthErr] = useState(false);
  const [stats, setStats]       = useState<Record<string, number> | null>(null);
  const [statsErr, setStatsErr] = useState(false);
  const [runtimes, setRuntimes] = useState<Record<string, RuntimeInfo> | null>(null);
  const [runtimesErr, setRuntimesErr] = useState(false);
  const [prefs, setPrefs]       = useState<UserPrefs>(loadPrefs);
  const [saved, setSaved]       = useState(false);
  const [saveError, setSaveError] = useState(false);
  const [refreshing, setRefreshing] = useState(false);

  const loadSystemInfo = useCallback(() => {
    setRefreshing(true);
    Promise.all([
      apiFetch("/api/health/full")
        .then(r => parseJSON<{ status: string; checks: { database?: string; pg_version?: string } }>(r, "/api/health/full"))
        .then(d => { setHealth({ status: d.status, db: d.checks.database ?? t("system.unknown"), pg_version: d.checks.pg_version ?? "" }); setHealthErr(false); })
        .catch(() => { setHealth(null); setHealthErr(true); }),
      apiFetch(`/api/stats`)
        .then(r => parseJSON<Record<string, number>>(r, "/api/stats"))
        .then(data => { setStats(data); setStatsErr(false); })
        .catch(() => { setStats(null); setStatsErr(true); }),
      apiFetch(`/api/runtimes`)
        .then(r => parseJSON<{ runtimes?: Record<string, RuntimeInfo> }>(r, "/api/runtimes"))
        .then(d => { setRuntimes(d.runtimes ?? {}); setRuntimesErr(false); })
        .catch(() => { setRuntimes(null); setRuntimesErr(true); }),
    ]).finally(() => setRefreshing(false));
  }, [t]);

  // eslint-disable-next-line react-hooks/set-state-in-effect
  useEffect(() => { if (tab === "system") loadSystemInfo(); }, [loadSystemInfo, tab]);

  function updatePref<K extends keyof UserPrefs>(key: K, val: UserPrefs[K]) {
    const next = { ...prefs, [key]: val };
    try { savePrefs(next); setSaveError(false); }
    catch { setSaveError(true); setSaved(false); return; }
    setPrefs(next);
    if (key === "sidebarMode") setSidebarCollapsed(val === "collapsed");
    setSaved(true);
    setTimeout(() => setSaved(false), 1800);
  }

  const SETTINGS_NAV: { id: SettingsTab; label: string; icon: React.JSX.Element }[] = [
    { id: "account",    label: t("nav.account"),    icon: <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg> },
    { id: "system",     label: t("nav.system"),     icon: <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8"><rect x="2" y="3" width="20" height="14" rx="2"/><line x1="8" y1="21" x2="16" y2="21"/><line x1="12" y1="17" x2="12" y2="21"/></svg> },
    { id: "ai",         label: t("nav.ai"),         icon: <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8"><circle cx="12" cy="12" r="3"/><path d="M12 1v4M12 19v4M4.22 4.22l2.83 2.83M16.95 16.95l2.83 2.83M1 12h4M19 12h4M4.22 19.78l2.83-2.83M16.95 7.05l2.83-2.83"/></svg> },
    { id: "apiKeys",    label: t("nav.apiKeys"),    icon: <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8"><path d="M21 2l-2 2m-7.61 7.61a5.5 5.5 0 1 1-7.778 7.778 5.5 5.5 0 0 1 7.777-7.777zm0 0L15.5 7.5m0 0l3 3L22 7l-3-3m-3.5 3.5L19 4"/></svg> },
    { id: "appearance", label: t("nav.appearance"), icon: <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8"><circle cx="12" cy="12" r="10"/><path d="M12 2a10 10 0 0 1 0 20"/></svg> },
    { id: "about",      label: t("nav.about"),      icon: <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8"><circle cx="12" cy="12" r="10"/><line x1="12" y1="16" x2="12" y2="12"/><line x1="12" y1="8" x2="12.01" y2="8"/></svg> },
  ];

  const CHAT_MODELS: [string, string][] = [
    ["claude-sonnet-4-6",         `Claude Sonnet 4.6 · ${t("ai.modelRecommended")}`],
    ["claude-opus-4-8",           `Claude Opus 4.8 · ${t("ai.modelMostCapable")}`],
    ["claude-haiku-4-5-20251001", `Claude Haiku 4.5 · ${t("ai.modelFastest")}`],
  ];

  const BUILD_MODELS: [string, string][] = [
    ["claude-sonnet-4-6", "Claude Sonnet 4.6"],
    ["claude-opus-4-8",   "Claude Opus 4.8"],
  ];

  const THEME_OPTIONS = [
    { id: "dark"          as const, label: t("appearance.themeDark"),         bg: "#15121F" },
    { id: "light"         as const, label: t("appearance.themeLight"),        bg: "#F5F4FA" },
    { id: "high-contrast" as const, label: t("appearance.themeHighContrast"), bg: "#000000", swatchBorder: "#FFFF00" },
  ];

  const LANG_OPTIONS = [
    { id: "en" as const, label: "English" },
    { id: "ar" as const, label: "العربية" },
  ];

  return (
    <>
      <header style={S.header}>
        <span style={S.headerTitle}>{t("title")}</span>
        {saved && (
          <span style={{ fontSize: 12, color: "var(--green)", fontWeight: 500, display: "flex", alignItems: "center", gap: 5 }}>
            <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5"><polyline points="20 6 9 17 4 12"/></svg>
            {t("saved")}
          </span>
        )}
      </header>
      {saveError && <div role="alert" style={{ padding: "10px 20px", color: "var(--red)" }}>{t("saveError")}</div>}
      <div className="flow-settings-layout">
        {/* Left nav */}
        <nav ref={navRef} className="flow-settings-nav" aria-label={t("nav.label")}>
          <div className="section-label" style={{ marginBottom: 10, paddingInlineStart: 10 }}>{t("nav.label")}</div>
          {SETTINGS_NAV.map(n => (
            <button
              type="button"
              key={n.id}
              className={`settings-nav-item${tab === n.id ? " active" : ""}`}
              aria-current={tab === n.id ? "page" : undefined}
              onClick={() => setTab(n.id)}
              aria-pressed={tab === n.id}
            >
              {n.icon}
              {n.label}
            </button>
          ))}
        </nav>

        {/* Content area */}
        <div className="flow-settings-content">

          {/* ── System ──────────────────────────────────────────────────── */}
          {tab === "system" && (
            <div style={{ display: "flex", flexDirection: "column", gap: 16, maxWidth: 600, animation: "slideUp .2s ease" }}>
              <div>
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 12 }}>
                  <div className="section-label">{t("system.backend")}</div>
                  <button
                    onClick={loadSystemInfo}
                    disabled={refreshing}
                    style={{ fontSize: 12, color: "var(--accent-2)", background: "none", border: "none", cursor: refreshing ? "not-allowed" : "pointer", opacity: refreshing ? 0.5 : 1, padding: "2px 6px", display: "flex", alignItems: "center", gap: 4 }}
                    aria-label={t("system.refresh")}
                  >
                    <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" style={{ transform: refreshing ? "rotate(360deg)" : "none", transition: refreshing ? "transform 0.6s linear" : "none" }}>
                      <polyline points="23 4 23 10 17 10"/><polyline points="1 20 1 14 7 14"/>
                      <path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15"/>
                    </svg>
                    {t("system.refresh")}
                  </button>
                </div>
                <GlassCard lift={false}>
                  {health ? (
                    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                      <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                        <span style={{ width: 8, height: 8, borderRadius: "50%", background: "var(--green)", flexShrink: 0, boxShadow: "0 0 8px var(--green)" }} />
                        <span style={{ fontSize: 13, fontWeight: 600, color: "var(--green)" }}>{t("system.backendOnline")}</span>
                      </div>
                      <hr className="divider" />
                      <Row label={t("system.status")}     value={health.status} />
                      <Row label={t("system.database")}   value={health.db} />
                      {health.pg_version && <Row label={t("system.postgresql")} value={health.pg_version.split(" on ")[0]} />}
                    </div>
                  ) : (
                    <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                      <span style={{ width: 8, height: 8, borderRadius: "50%", background: healthErr ? "var(--red)" : "var(--t5)", flexShrink: 0 }} />
                      <span style={{ fontSize: 13, color: healthErr ? "var(--red)" : "var(--t4)" }}>
                        {healthErr ? (
                          <>{t("system.backendUnavailable")}</>
                        ) : t("system.checking")}
                      </span>
                    </div>
                  )}
                </GlassCard>
              </div>

              {runtimesErr ? (
                <div role="alert" style={{ padding: "10px 14px", borderRadius: 10, background: "var(--red-dim)", color: "var(--red)", fontSize: 13 }}>
                  {t("system.runtimesUnavailable")}{" "}
                  <button onClick={loadSystemInfo} style={{ color: "inherit", background: "none", border: "none", textDecoration: "underline", cursor: "pointer" }}>{t("system.refresh")}</button>
                </div>
              ) : runtimes && Object.keys(runtimes).length > 0 ? (
                <div>
                  <div className="section-label" style={{ marginBottom: 12 }}>{t("system.runtimes")}</div>
                  <GlassCard lift={false}>
                    <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                      {Object.entries(runtimes).map(([name, info]) => (
                        <div key={name} style={{ display: "flex", justifyContent: "space-between", alignItems: "center", fontSize: 13 }}>
                          <span style={{ color: "var(--t3)", fontFamily: "var(--font-mono)", fontSize: 12 }}>{name}</span>
                          <span className={`badge badge-${info?.available ? "green" : "muted"}`}>{info?.available ? (info.version ?? t("system.runtimeAvailable")) : t("system.runtimeNotOnServer")}</span>
                        </div>
                      ))}
                    </div>
                    {Object.values(runtimes).some(info => !info?.available) && (
                      <p style={{ margin: "12px 0 0", fontSize: 12, color: "var(--t3)" }}>{t("system.runtimesHint")}</p>
                    )}
                  </GlassCard>
                </div>
              ) : null}

              {statsErr && (
                <div role="alert" style={{ padding: "10px 14px", borderRadius: 10, background: "var(--red-dim)", color: "var(--red)", fontSize: 13 }}>
                  {t("system.usageUnavailable")}{" "}
                  <button onClick={loadSystemInfo} style={{ color: "inherit", background: "none", border: "none", textDecoration: "underline", cursor: "pointer" }}>{t("system.refresh")}</button>
                </div>
              )}
              <WorkspaceDetails kind="summary">
{stats && (
                <div>
                  <div className="section-label" style={{ marginBottom: 12 }}>{t("system.usage")}</div>
                  <GlassCard lift={false}>
                    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                      <Row label={t("system.projects")}      value={String(stats.projects ?? 0)} />
                      <Row label={t("system.conversations")} value={String(stats.conversations ?? 0)} />
                      <Row label={t("system.messages")}      value={String(stats.messages ?? 0)} />
                      <Row label={t("system.agentRuns")}     value={String(stats.agent_runs ?? 0)} />
                      <Row label={t("system.successRate")}   value={<span style={{ color: "var(--green)", fontWeight: 600 }}>{stats.success_rate ?? 0}%</span>} />
                    </div>
                  </GlassCard>
                </div>
              )}
</WorkspaceDetails>

              <div>
                <div className="section-label" style={{ marginBottom: 12 }}>{t("system.shortcuts")}</div>
                <GlassCard lift={false}>
                  <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
                    {([
                      [t("system.sectionGlobal"),        null,                        null],
                      [null,             "⌘K / Ctrl+K",              t("system.kbd.openPalette")],
                      [null,             "Esc",                       t("system.kbd.closeModals")],
                      [null,             "↑↓ + Enter",                t("system.kbd.navigatePalette")],
                      [t("system.sectionChat"),           null,                        null],
                      [null,             "Enter",                     t("system.kbd.sendMessage")],
                      [null,             "Shift+Enter",               t("system.kbd.newLine")],
                      [t("system.sectionDesignStudio"),  null,                        null],
                      [null,             "Ctrl+Z / ⌘Z",              t("system.kbd.undo")],
                      [null,             "Ctrl+Y / Ctrl+Shift+Z",    t("system.kbd.redo")],
                      [null,             "Ctrl+S / ⌘S",              t("system.kbd.saveCanvas")],
                      [null,             "Delete / Backspace",        t("system.kbd.deleteSelected")],
                      [null,             "Ctrl+C / ⌘C",              t("system.kbd.copySelected")],
                      [null,             "Ctrl+V / ⌘V",              t("system.kbd.paste")],
                      [null,             "Ctrl+A / ⌘A",              t("system.kbd.selectAll")],
                      [null,             "Ctrl++ / Ctrl+-",           t("system.kbd.zoom")],
                      [null,             "Ctrl+0 / ⌘0",              t("system.kbd.resetZoom")],
                      [null,             "Esc",                       t("system.kbd.deselect")],
                      [null,             "R",                         t("system.kbd.rectangleTool")],
                      [null,             "C",                         t("system.kbd.circleTool")],
                      [null,             "T",                         t("system.kbd.textTool")],
                    ] as [string | null, string | null, string | null][]).map(([section, kbd, desc], i) =>
                      section ? (
                        <div key={i} style={{ fontSize: 11, fontWeight: 700, color: "var(--ta)", letterSpacing: "0.08em", textTransform: "uppercase", marginTop: i === 0 ? 0 : 12, marginBottom: 4 }}>{section}</div>
                      ) : (
                        <div key={i} style={{ display: "flex", justifyContent: "space-between", alignItems: "center", fontSize: 13, padding: "3px 0" }}>
                          <span style={{ color: "var(--t4)" }}>{desc}</span>
                          <code style={{ ...codeStyle, fontSize: 11 }}>{kbd}</code>
                        </div>
                      )
                    )}
                  </div>
                </GlassCard>
              </div>
            </div>
          )}

          {/* ── AI & Models ─────────────────────────────────────────────── */}
          {tab === "ai" && (
            <div style={{ display: "flex", flexDirection: "column", gap: 16, maxWidth: 600, animation: "slideUp .2s ease" }}>
              <div>
                <div className="section-label" style={{ marginBottom: 12 }}>{t("ai.anthropicApi")}</div>
                <GlassCard lift={false}>
                  <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
                    <div style={{ display: "flex", alignItems: "flex-start", gap: 10, padding: "10px 14px", borderRadius: 10, background: "var(--accent-dim)", border: "1px solid var(--accent-border)" }}>
                      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="var(--accent-2)" strokeWidth="2" style={{ flexShrink: 0, marginTop: 1 }}><circle cx="12" cy="12" r="10"/><line x1="12" y1="16" x2="12" y2="12"/><line x1="12" y1="8" x2="12.01" y2="8"/></svg>
                      <div style={{ fontSize: 12, color: "var(--t3)", lineHeight: 1.6 }}>
                        {t("ai.apiKeyHint", { key: "ANTHROPIC_API_KEY", envFile: ".env" })}
                      </div>
                    </div>
                    <a href="https://console.anthropic.com/settings/billing" target="_blank" rel="noopener noreferrer"
                      style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 12, color: "var(--accent-2)" }}>
                      <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><polyline points="15 3 21 3 21 9"/><line x1="10" y1="14" x2="21" y2="3"/></svg>
                      {t("ai.manageBilling")}
                    </a>
                  </div>
                </GlassCard>
              </div>

              <div>
                <div className="section-label" style={{ marginBottom: 12 }}>{t("ai.defaultModels")}</div>
                <GlassCard lift={false}>
                  <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
                    <div>
                      <label className="g-label" htmlFor="settings-chat-model">{t("ai.chatModel")}</label>
                      <select
                        id="settings-chat-model"
                        className="g-input"
                        value={prefs.chatModel}
                        onChange={e => updatePref("chatModel", e.target.value)}
                      >
                        {CHAT_MODELS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                      </select>
                      <div style={{ color: "var(--t4)", marginTop: 5, fontSize: 11 }}>{t("ai.chatModelHint")}</div>
                    </div>
                    <div>
                      <label className="g-label" htmlFor="settings-build-model">{t("ai.buildModel")}</label>
                      <select
                        id="settings-build-model"
                        className="g-input"
                        value={prefs.buildModel}
                        onChange={e => updatePref("buildModel", e.target.value)}
                      >
                        {BUILD_MODELS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                      </select>
                      <div style={{ color: "var(--t4)", marginTop: 5, fontSize: 11 }}>{t("ai.buildModelHint")}</div>
                    </div>
                  </div>
                </GlassCard>
              </div>
            </div>
          )}

          {/* ── Appearance ──────────────────────────────────────────────── */}
          {tab === "appearance" && (
            <div style={{ display: "flex", flexDirection: "column", gap: 16, maxWidth: 600, animation: "slideUp .2s ease" }}>
              <div>
                <div className="section-label" style={{ marginBottom: 12 }}>{t("appearance.theme")}</div>
                <GlassCard lift={false}>
                  <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
                    <div style={{ display: "flex", gap: 10 }}>
                      {THEME_OPTIONS.map(opt => (
                        <button
                          key={opt.id}
                          onClick={() => setTheme(opt.id)}
                          aria-pressed={theme === opt.id}
                          style={{
                            flex: 1, border: `2px solid ${theme === opt.id ? "var(--accent)" : "var(--b1)"}`,
                            borderRadius: 12, padding: 12, cursor: "pointer",
                            textAlign: "center" as const, background: "transparent",
                          }}
                        >
                          <div style={{ width: "100%", height: 50, borderRadius: 8, background: opt.bg, marginBottom: 8, border: `1px solid ${"swatchBorder" in opt ? opt.swatchBorder : "rgba(128,128,128,0.15)"}` }} />
                          <div style={{ fontSize: 12, fontWeight: 500, color: theme === opt.id ? "var(--accent)" : "var(--t3)" }}>{opt.label}</div>
                        </button>
                      ))}
                    </div>
                    <hr className="divider" />
                    <div>
                      <label className="g-label" htmlFor="settings-sidebar-mode">{t("appearance.sidebarDefault")}</label>
                      <select
                        id="settings-sidebar-mode"
                        className="g-input"
                        value={prefs.sidebarMode}
                        onChange={e => updatePref("sidebarMode", e.target.value as UserPrefs["sidebarMode"])}
                      >
                        <option value="expanded">{t("appearance.sidebarExpanded")}</option>
                        <option value="collapsed">{t("appearance.sidebarCollapsed")}</option>
                      </select>
                    </div>
                  </div>
                </GlassCard>
              </div>

              <div>
                <div className="section-label" style={{ marginBottom: 12 }}>{t("appearance.language")}</div>
                <GlassCard lift={false}>
                  <div style={{ display: "flex", gap: 10 }}>
                    {LANG_OPTIONS.map(l => (
                      <button
                        key={l.id}
                        onClick={() => setLang(l.id)}
                        aria-pressed={lang === l.id}
                        style={{
                          flex: 1, border: `2px solid ${lang === l.id ? "var(--accent)" : "var(--b1)"}`,
                          borderRadius: 12, padding: 12, cursor: "pointer",
                          textAlign: "center" as const, background: "transparent",
                          fontSize: 13, fontWeight: 500, color: lang === l.id ? "var(--accent)" : "var(--t3)",
                        }}
                      >
                        {l.label}
                      </button>
                    ))}
                  </div>
                </GlassCard>
              </div>
            </div>
          )}

          {/* ── Account & security ───────────────────────────────────────── */}
          {tab === "account" && <AccountSecurityTab />}

          {tab === "account" && <AccountTab />}

          {/* ── API Keys ────────────────────────────────────────────────── */}

          {tab === "apiKeys" && (
            <ApiKeysTab orgId={currentOrgId} />
          )}

          {/* ── About ───────────────────────────────────────────────────── */}
          {tab === "about" && (
            <div style={{ display: "flex", flexDirection: "column", gap: 16, maxWidth: 600, animation: "slideUp .2s ease" }}>
              <GlassCard lift={false} style={{ display: "flex", gap: 20, alignItems: "center" }}>
                <BrandMark size={52} />
                <div>
                  <div style={{ fontSize: 20, fontWeight: 700, color: "var(--t1)", letterSpacing: "-0.4px" }}><BrandWordmark /></div>
                  <div style={{ fontSize: 13, color: "var(--t4)", marginTop: 2 }}>{t("about.tagline")}</div>
                  <div style={{ fontSize: 12, color: "var(--t5)", marginTop: 6 }}>{t("about.poweredBy")}</div>
                </div>
              </GlassCard>
              <div>
                <div className="section-label" style={{ marginBottom: 12 }}>{t("about.stack")}</div>
                <GlassCard lift={false}>
                  <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                    <Row label={t("about.frontend")} value="React 19 + Vite 8 + TypeScript" />
                    <Row label={t("about.backend")}  value="FastAPI + asyncpg" />
                    <Row label={t("about.database")} value="PostgreSQL" />
                    <Row label={t("about.ai")}       value="Anthropic Claude" />
                    <Row label={t("about.runtime")}  value="Python 3.11 + Node.js 20 LTS" />
                  </div>
                </GlassCard>
              </div>
              <div>
                <div className="section-label" style={{ marginBottom: 12 }}>{t("about.license")}</div>
                <GlassCard lift={false}>
                  <div style={{ fontSize: 13, color: "var(--t4)", lineHeight: 1.7 }}>
                    {t("about.copyright", { year: new Date().getFullYear() })}
                  </div>
                </GlassCard>
              </div>
            </div>
          )}

        </div>
      </div>
    </>
  );
}
