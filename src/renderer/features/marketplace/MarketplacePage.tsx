import { C } from "../../shared/lib/theme";
/**
 * MarketplacePage — browse, search, and install agents, plugins, workflows,
 * themes, and datasets from the Flow marketplace.
 *
 * Backed by:  GET  /marketplace/listings, /marketplace/categories, /marketplace/search
 *             POST /marketplace/listings/{id}/install, .../uninstall, .../rollback
 *             GET  /marketplace/listings/{id}/{versions,dependencies,reviews}
 *             GET  /marketplace/publishers/{org_id}
 *
 * Field names and response shapes here match app/routers/marketplace.py and
 * app/marketplace/store.py exactly (list endpoints return {items,...}, not
 * {listings} or {results}; items use `type`/`price_usd`/`rating`/`installs`,
 * not `item_type`/`price`/`rating_avg`/`install_count`).
 */
import { useState, useEffect, useCallback } from "react";
import { useTranslation } from "react-i18next";
import { motion } from "framer-motion";
import { apiFetch, parseJSON } from "../../shared/utils/api";
import { useToast } from "../../contexts/toast";
import { useOrg } from "../../contexts/OrgContext";
import { GoldButton, GlassCard } from "../../shared/ui/gold";
import { EmptyState } from "../../shared/ui/EmptyState";
import { VersionsTab } from "./tabs/VersionsTab";
import { DependenciesTab } from "./tabs/DependenciesTab";
import { ReviewsTab } from "./tabs/ReviewsTab";
import { PublisherTab } from "./tabs/PublisherTab";

// ── Types ─────────────────────────────────────────────────────────────────────

type ItemType = "agent" | "plugin" | "theme" | "template" | "prompt_pack" | "workflow" | "dataset" | "model";

interface Listing {
  id: string;
  name: string;
  description: string;
  type: ItemType;
  author: string;
  version: string;
  pricing: "free" | "one_time" | "subscription" | "pay_per_use";
  price_usd: number;
  tags: string[];
  rating: number;
  rating_count: number;
  installs: number;
  created_at: number;
  verified: boolean;
  visibility: "public" | "private" | "internal";
  owner_organization_id: string | null;
}

interface ListingsResponse { items: Listing[]; total: number; page: number; per_page: number; pages: number }
interface Category { slug: string; label: string; icon: string; description: string | null; sort_order: number; item_count: number }

// ── Helpers ───────────────────────────────────────────────────────────────────

const TYPE_META: Record<ItemType, { icon: string; color: string }> = {
  agent:       { icon: "🤖", color: C.blue },
  plugin:      { icon: "🔌", color: C.purple },
  theme:       { icon: "🎨", color: C.pink },
  template:    { icon: "📄", color: C.green },
  prompt_pack: { icon: "💬", color: C.amber },
  workflow:    { icon: "⚡", color: "#22d3ee" },
  dataset:     { icon: "📊", color: C.orange },
  model:       { icon: "🧠", color: "#e879f9" },
};

function Stars({ rating, count }: { rating: number; count: number }) {
  const filled = Math.round(rating);
  return (
    <span style={{ display: "inline-flex", alignItems: "center", gap: 4, fontSize: 12, color: C.amber }}>
      {"★".repeat(filled)}{"☆".repeat(5 - filled)}
      <span style={{ color: "var(--t4)", fontSize: 11 }}>({count})</span>
    </span>
  );
}

function PriceBadge({ priceUsd }: { priceUsd: number }) {
  const { t } = useTranslation("marketplace");
  if (priceUsd === 0) return (
    <span style={{ fontSize: 12, fontWeight: 700, color: C.green, background: "rgba(52,211,153,.12)", padding: "2px 8px", borderRadius: 99, border: "1px solid rgba(52,211,153,.25)" }}>
      {t("price.free")}
    </span>
  );
  return (
    <span style={{ fontSize: 12, fontWeight: 700, color: "var(--t1)" }}>
      ${priceUsd.toFixed(2)}
    </span>
  );
}

// ── Listing card ─────────────────────────────────────────────────────────────

function ListingCard({ item, onInstall, onUninstall, onToggleDetails, installing, installed, expanded }: {
  item: Listing;
  onInstall: (id: string) => void;
  onUninstall: (id: string) => void;
  onToggleDetails: (id: string) => void;
  installing: boolean;
  installed: boolean;
  expanded: boolean;
}) {
  const { t } = useTranslation("marketplace");
  const meta = TYPE_META[item.type] ?? { icon: "📦", color: "var(--ta)" };
  const typeLabel = t(`types.${item.type}`, { defaultValue: item.type });

  return (
    <GlassCard
      className="g-listing-card"
      style={{
        display: "flex", flexDirection: "column", padding: 0, overflow: "hidden",
        ...(expanded ? { borderColor: `${meta.color}60`, boxShadow: "var(--shadow-glow)" } : {}),
      }}
    >
      {/* Gallery-tile banner — colour-washed strip using the type's own
          accent so the grid reads as a template gallery even though these
          listings have no real preview image. */}
      <div
        role="button" tabIndex={0}
        style={{
          position: "relative", height: 36, flexShrink: 0, cursor: "pointer",
          background: `linear-gradient(135deg, ${meta.color}28, ${meta.color}10)`,
          display: "flex", alignItems: "center", justifyContent: "center",
        }}
        onClick={() => onToggleDetails(item.id)}
        onKeyDown={e => e.key === "Enter" && onToggleDetails(item.id)}
      >
        <span style={{ fontSize: 20 }}>{meta.icon}</span>
        {item.visibility !== "public" && (
          <span style={{
            position: "absolute", top: 10, insetInlineEnd: 10,
            fontSize: 10, fontWeight: 700, letterSpacing: "0.6px",
            background: "var(--bg-elevated)", color: "var(--t3)",
            padding: "2px 8px", borderRadius: 99,
          }}>
            {t(`visibility.${item.visibility}`, { defaultValue: item.visibility.toUpperCase() })}
          </span>
        )}
      </div>

      <div style={{ display: "flex", flexDirection: "column", gap: 12, padding: "14px 16px 16px" }}>
        {/* Header */}
        <div>
          <div style={{ display: "flex", alignItems: "center", gap: 6, marginBottom: 2 }}>
            <span style={{ fontSize: 14, fontWeight: 700, color: "var(--t1)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
              {item.name}
            </span>
            {item.verified && (
              <svg width="14" height="14" viewBox="0 0 24 24" fill={meta.color} style={{ flexShrink: 0 }}>
                <path d="M9 12l2 2 4-4M21 12c0 4.97-4.03 9-9 9S3 16.97 3 12 7.03 3 12 3s9 4.03 9 9z" />
              </svg>
            )}
          </div>
          <div style={{ fontSize: 11, color: "var(--t4)" }}>{t("card.byAuthor", { author: item.author, version: item.version })}</div>
        </div>

        {/* Description */}
        <p style={{
          fontSize: 13, color: "var(--t3)", lineHeight: 1.5, margin: 0,
          display: "-webkit-box", WebkitLineClamp: 2, WebkitBoxOrient: "vertical", overflow: "hidden",
        }}>
          {item.description}
        </p>

        {/* Tags */}
        {item.tags.length > 0 && (
          <div style={{ display: "flex", flexWrap: "wrap", gap: 4 }}>
            <span style={{
              fontSize: 11, fontWeight: 600, padding: "2px 8px", borderRadius: 99,
              background: `${meta.color}15`, color: meta.color, border: `1px solid ${meta.color}25`,
            }}>
              {meta.icon} {typeLabel}
            </span>
            {item.tags.slice(0, 3).map(t => (
              <span key={t} style={{
                fontSize: 11, padding: "2px 8px", borderRadius: 99,
                background: "var(--bg-card)", color: "var(--t4)",
                border: "1px solid var(--border)",
              }}>
                {t}
              </span>
            ))}
          </div>
        )}

        {/* Footer */}
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginTop: "auto" }}>
          <div style={{ display: "flex", flexDirection: "column", gap: 3 }}>
            <Stars rating={item.rating} count={item.rating_count} />
            <span style={{ fontSize: 11, color: "var(--t5)" }}>
              {t("card.installs", { count: item.installs.toLocaleString() })}
            </span>
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <GoldButton variant="ghost" onClick={() => onToggleDetails(item.id)}>
              {expanded ? t("card.hide") : t("card.details")}
            </GoldButton>
            <PriceBadge priceUsd={item.price_usd} />
            {installed ? (
              <GoldButton variant="ghost" disabled={installing} onClick={() => onUninstall(item.id)}>
                {installing ? "…" : t("card.uninstall")}
              </GoldButton>
            ) : (
              <GoldButton variant="primary" disabled={installing} onClick={() => onInstall(item.id)}>
                {installing ? "…" : item.price_usd === 0 ? t("card.install") : t("card.buy")}
              </GoldButton>
            )}
          </div>
        </div>
      </div>
    </GlassCard>
  );
}

// ── Detail panel (Versions / Dependencies / Reviews / Publisher tabs) ────────

type DetailTab = "versions" | "dependencies" | "reviews" | "publisher";

function DetailPanel({ item, onClose, canManage, onRolledBack }: {
  item: Listing;
  onClose: () => void;
  canManage: boolean;
  onRolledBack: () => void;
}) {
  const { t } = useTranslation("marketplace");
  const [tab, setTab] = useState<DetailTab>("versions");
  const DETAIL_TABS: [DetailTab, string][] = [
    ["versions", t("detailPanel.tabVersions")], ["dependencies", t("detailPanel.tabDependencies")],
    ["reviews", t("detailPanel.tabReviews")], ["publisher", t("detailPanel.tabPublisher")],
  ];

  return (
    <div style={{
      background: "var(--bg-surface)", border: "1px solid var(--border)", borderRadius: 14,
      padding: "16px 20px", marginBottom: 16,
    }}>
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 12 }}>
        <span style={{ fontSize: 14, fontWeight: 700, color: "var(--t1)" }}>{item.name}</span>
        <button onClick={onClose} style={{ background: "none", border: "none", cursor: "pointer", color: "var(--t4)", fontSize: 18, lineHeight: 1, padding: 4 }}>×</button>
      </div>
      <div style={{ display: "flex", gap: 6, marginBottom: 14, borderBottom: "1px solid var(--border)", paddingBottom: 10 }}>
        {DETAIL_TABS.map(([id, label]) => (
          <button key={id} onClick={() => setTab(id)} style={{
            padding: "6px 12px", borderRadius: 8, border: "none", cursor: "pointer", fontSize: 12, fontWeight: 500,
            background: tab === id ? "var(--accent-dim)" : "var(--bg-card)",
            color: tab === id ? "var(--accent-2)" : "var(--t4)",
          }}>
            {label}
          </button>
        ))}
      </div>
      {tab === "versions" && (
        <VersionsTab listingId={item.id} currentVersion={item.version} canManage={canManage} onRolledBack={onRolledBack} />
      )}
      {tab === "dependencies" && <DependenciesTab listingId={item.id} />}
      {tab === "reviews" && <ReviewsTab listingId={item.id} />}
      {tab === "publisher" && <PublisherTab ownerOrganizationId={item.owner_organization_id} author={item.author} />}
    </div>
  );
}

// ── Category pills ────────────────────────────────────────────────────────────

function CategoryBar({ categories, active, onChange }: {
  categories: Category[];
  active: string;
  onChange: (c: string) => void;
}) {
  const { t } = useTranslation("marketplace");
  return (
    <div style={{ display: "flex", gap: 6, overflowX: "auto", paddingBottom: 4, flexShrink: 0 }}>
      <button
        onClick={() => onChange("all")}
        style={{
          padding: "7px 14px", borderRadius: 99, cursor: "pointer",
          fontSize: 12, fontWeight: 600, whiteSpace: "nowrap",
          background: active === "all" ? "var(--accent-dim)" : "var(--bg-card)",
          color: active === "all" ? "var(--accent-2)" : "var(--t4)",
          outline: "none",
          border: active === "all" ? "1px solid var(--accent-border)" : "1px solid transparent",
        }}
      >
        {t("categoryBar.all")}
      </button>
      {categories.map(c => {
        const isActive = active === c.slug;
        const meta = TYPE_META[c.slug as ItemType];
        const color = meta?.color ?? "var(--accent-2)";
        return (
          <button
            key={c.slug}
            onClick={() => onChange(c.slug)}
            style={{
              padding: "7px 14px", borderRadius: 99, cursor: "pointer",
              fontSize: 12, fontWeight: 600, whiteSpace: "nowrap",
              background: isActive ? `${color}22` : "var(--bg-card)",
              color: isActive ? color : "var(--t4)",
              outline: "none",
              border: isActive ? `1px solid ${color}40` : "1px solid transparent",
              transition: "all .15s",
            }}
          >
            {c.icon ?? meta?.icon ?? "📦"} {c.label} ({c.item_count})
          </button>
        );
      })}
    </div>
  );
}

// ── Main Page ─────────────────────────────────────────────────────────────────

type SortBy = "verified" | "rating" | "installs" | "newest";

export function MarketplacePage() {
  const { t } = useTranslation("marketplace");
  const toast = useToast();
  const { currentOrgId } = useOrg();
  const [listings, setListings]     = useState<Listing[]>([]);
  const [categories, setCategories] = useState<Category[]>([]);
  const [loading, setLoading]       = useState(true);
  const [search, setSearch]         = useState("");
  const [category, setCategory]     = useState("all");
  const [sortBy, setSortBy]         = useState<SortBy>("installs");
  const [installing, setInstalling] = useState<Record<string, boolean>>({});
  const [installedIds, setInstalledIds] = useState<Set<string>>(new Set());
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [searchTimer, setSearchTimer] = useState<ReturnType<typeof setTimeout> | null>(null);

  const load = useCallback(async (q = "", type = "all") => {
    setLoading(true);
    try {
      const params = new URLSearchParams({ per_page: "50" });
      if (type !== "all") params.set("type", type);
      let d: ListingsResponse;
      if (q) {
        params.set("q", q);
        const r = await apiFetch(`/marketplace/search?${params}`);
        if (!r.ok) throw new Error();
        d = await parseJSON<ListingsResponse>(r, "/marketplace/search");
      } else {
        const r = await apiFetch(`/marketplace/listings?${params}`);
        if (!r.ok) throw new Error();
        d = await parseJSON<ListingsResponse>(r, "/marketplace/listings");
      }
      setListings(d.items ?? []);
    } catch {
      toast(t("toast.loadFailed"), "err");
    } finally {
      setLoading(false);
    }
  }, [toast, t]);

  const loadCategories = useCallback(async () => {
    try {
      const r = await apiFetch("/marketplace/categories");
      if (!r.ok) return;
      const d = await parseJSON<Category[]>(r, "/marketplace/categories");
      setCategories(d);
    } catch { /* best-effort */ }
  }, []);

  useEffect(() => { void Promise.resolve().then(() => { void load(); void loadCategories(); }); }, [load, loadCategories]);

  const handleSearch = (q: string) => {
    setSearch(q);
    if (searchTimer) clearTimeout(searchTimer);
    setSearchTimer(setTimeout(() => void load(q, category), 350));
  };

  const handleCategory = (c: string) => {
    setCategory(c);
    void load(search, c);
  };

  const handleInstall = async (id: string) => {
    if (!currentOrgId) { toast(t("toast.selectOrgFirst"), "err"); return; }
    setInstalling(p => ({ ...p, [id]: true }));
    try {
      const r = await apiFetch(`/marketplace/listings/${id}/install`, { method: "POST" });
      if (!r.ok) {
        const body = await r.json().catch(() => ({}));
        throw new Error(body?.detail ?? t("toast.installFailed"));
      }
      toast(t("toast.installed"), "ok");
      setInstalledIds(prev => new Set(prev).add(id));
      void load(search, category);
    } catch (e) {
      toast(e instanceof Error ? e.message : t("toast.installFailed"), "err");
    } finally {
      setInstalling(p => ({ ...p, [id]: false }));
    }
  };

  const handleUninstall = async (id: string) => {
    if (!currentOrgId) return;
    setInstalling(p => ({ ...p, [id]: true }));
    try {
      const r = await apiFetch(`/marketplace/listings/${id}/uninstall`, { method: "POST" });
      if (!r.ok) throw new Error();
      toast(t("toast.uninstalled"), "ok");
      setInstalledIds(prev => { const next = new Set(prev); next.delete(id); return next; });
    } catch {
      toast(t("toast.uninstallFailed"), "err");
    } finally {
      setInstalling(p => ({ ...p, [id]: false }));
    }
  };

  const toggleDetails = (id: string) => setExpandedId(prev => (prev === id ? null : id));

  // Sort
  const sorted = [...listings].sort((a, b) => {
    if (sortBy === "verified") return (b.verified ? 1 : 0) - (a.verified ? 1 : 0);
    if (sortBy === "rating")   return b.rating - a.rating;
    if (sortBy === "installs") return b.installs - a.installs;
    if (sortBy === "newest")   return b.created_at - a.created_at;
    return 0;
  });

  const SORT_OPTIONS: [SortBy, string][] = [
    ["verified", t("header.sortVerified")],
    ["rating",   t("header.sortTopRated")],
    ["installs", t("header.sortMostUsed")],
    ["newest",   t("header.sortNewest")],
  ];

  const expandedItem = expandedId ? listings.find(l => l.id === expandedId) ?? null : null;

  return (
    <>
      {/* Header */}
      <header style={{
        padding: "20px 24px 16px", borderBottom: "1px solid var(--border)",
        background: "var(--bg-surface)", flexShrink: 0, display: "flex", flexDirection: "column", gap: 14,
      }}>
        <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
          <span style={{ fontSize: 20, fontWeight: 700, letterSpacing: "-0.3px", color: "var(--t1)" }}>
            {t("header.title")}
          </span>
          <span style={{ fontSize: 11, fontWeight: 700, padding: "2px 8px", borderRadius: 99,
                         background: "var(--accent-dim)", color: "var(--accent-2)", border: "1px solid var(--accent-border)" }}>
            {t("header.itemCount", { count: listings.length })}
          </span>
          <div style={{ marginInlineStart: "auto", display: "flex", gap: 6 }}>
            {SORT_OPTIONS.map(([id, label]) => (
              <button key={id} onClick={() => setSortBy(id)} style={{
                padding: "6px 12px", borderRadius: 8, border: "none", cursor: "pointer", fontSize: 12, fontWeight: 500,
                background: sortBy === id ? "var(--accent-dim)" : "var(--bg-card)",
                color: sortBy === id ? "var(--accent-2)" : "var(--t4)",
                transition: "all .15s",
              }}>{label}</button>
            ))}
          </div>
        </div>

        {/* Search — a prominent, pill-shaped bar leads the gallery, Canva-style */}
        <div style={{ position: "relative", display: "flex", alignItems: "center" }}>
          <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"
            style={{ position: "absolute", insetInlineStart: 18, color: "var(--t4)", pointerEvents: "none" }}>
            <circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/>
          </svg>
          <input
            value={search}
            onChange={e => handleSearch(e.target.value)}
            placeholder={t("header.searchPlaceholder")}
            style={{
              width: "100%", paddingBlock: 13, paddingInline: "46px 18px", fontSize: 15,
              background: "var(--bg-base)", border: "1px solid var(--border)",
              borderRadius: "var(--r-full)", color: "var(--t1)", outline: "none", boxSizing: "border-box",
              fontFamily: "inherit", transition: "border-color .15s, box-shadow .15s",
            }}
          />
          {search && (
            <button onClick={() => { setSearch(""); void load("", category); }} style={{
              position: "absolute", insetInlineEnd: 14, background: "none", border: "none",
              cursor: "pointer", color: "var(--t4)", padding: 4, fontSize: 16, lineHeight: 1,
            }}>×</button>
          )}
        </div>

        {/* Category filter */}
        <CategoryBar categories={categories} active={category} onChange={handleCategory} />
      </header>

      {/* Grid */}
      <div style={{ flex: 1, overflowY: "auto", padding: 24 }}>
        {expandedItem && (
          <DetailPanel
            item={expandedItem}
            onClose={() => setExpandedId(null)}
            canManage={!!currentOrgId}
            onRolledBack={() => void load(search, category)}
          />
        )}
        {loading ? (
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(280px, 1fr))", gap: 20 }}>
            {[1,2,3,4,5,6].map(i => (
              <div key={i} className="skeleton" style={{ height: 220, borderRadius: 14 }} />
            ))}
          </div>
        ) : sorted.length === 0 ? (
          <EmptyState
            icon={<span style={{ fontSize: 48 }}>🔍</span>}
            title={search ? t("empty.noResultsTitle", { search }) : t("empty.noListingsTitle")}
            description={search ? t("empty.noResultsDesc") : t("empty.noListingsDesc")}
          />
        ) : (
          <motion.div
            style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(280px, 1fr))", gap: 20 }}
            initial="hidden" animate="show"
            variants={{ show: { transition: { staggerChildren: 0.04 } } }}
          >
            {sorted.map(item => (
              <motion.div key={item.id} variants={{ hidden: { opacity: 0, y: 10 }, show: { opacity: 1, y: 0 } }}>
                <ListingCard
                  item={item}
                  onInstall={id => void handleInstall(id)}
                  onUninstall={id => void handleUninstall(id)}
                  onToggleDetails={toggleDetails}
                  installing={!!installing[item.id]}
                  installed={installedIds.has(item.id)}
                  expanded={expandedId === item.id}
                />
              </motion.div>
            ))}
          </motion.div>
        )}
      </div>
    </>
  );
}
