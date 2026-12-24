"""
Marketplace persistence — PostgreSQL primary, JSON-file fallback.

The store keeps the exact dict shape the marketplace API has always
returned, so swapping the backend is invisible to clients.

PostgreSQL tables:
  marketplace_items      current state of every listing
  marketplace_versions   semantic-version history + changelog per item
  marketplace_reviews    one row per review
  marketplace_installs   one row per install (auditable install history)

The JSON fallback (used when no DB pool is configured — dev/tests) reuses the
original file layout under $WORKSPACES/.marketplace/.
"""
from __future__ import annotations

import json
import logging
import time
import uuid
from typing import Any

import asyncpg

from app.core.config import WORKSPACES

log = logging.getLogger(__name__)

MARKETPLACE_SCHEMA = """
CREATE TABLE IF NOT EXISTS marketplace_items (
    id           TEXT PRIMARY KEY,
    name         VARCHAR(120) NOT NULL,
    type         VARCHAR(30)  NOT NULL,
    description  TEXT NOT NULL,
    author       TEXT NOT NULL DEFAULT 'anonymous',
    version      VARCHAR(30) NOT NULL DEFAULT '1.0.0',
    pricing      VARCHAR(20) NOT NULL DEFAULT 'free',
    price_usd    NUMERIC(10,2) NOT NULL DEFAULT 0,
    tags         TEXT[] NOT NULL DEFAULT '{}',
    metadata     JSONB NOT NULL DEFAULT '{}',
    installs     INT NOT NULL DEFAULT 0,
    rating       REAL NOT NULL DEFAULT 0,
    rating_count INT NOT NULL DEFAULT 0,
    verified     BOOLEAN NOT NULL DEFAULT false,
    created_at   DOUBLE PRECISION NOT NULL,
    updated_at   DOUBLE PRECISION NOT NULL,
    deleted_at   TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_mkt_items_type ON marketplace_items(type)  WHERE deleted_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_mkt_items_name ON marketplace_items(lower(name)) WHERE deleted_at IS NULL;

CREATE TABLE IF NOT EXISTS marketplace_versions (
    id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    item_id    TEXT NOT NULL REFERENCES marketplace_items(id) ON DELETE CASCADE,
    version    VARCHAR(30) NOT NULL,
    changelog  TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (item_id, version)
);

CREATE TABLE IF NOT EXISTS marketplace_reviews (
    id         TEXT PRIMARY KEY,
    item_id    TEXT NOT NULL REFERENCES marketplace_items(id) ON DELETE CASCADE,
    rating     REAL NOT NULL CHECK (rating >= 1 AND rating <= 5),
    comment    TEXT,
    reviewer   TEXT NOT NULL DEFAULT 'anonymous',
    created_at DOUBLE PRECISION NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_mkt_reviews_item ON marketplace_reviews(item_id);

CREATE TABLE IF NOT EXISTS marketplace_installs (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    item_id         TEXT NOT NULL REFERENCES marketplace_items(id) ON DELETE CASCADE,
    organization_id UUID,
    user_email      TEXT,
    version         VARCHAR(30),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_mkt_installs_item ON marketplace_installs(item_id);
"""

# Org-visibility model, added on top of the original 4-table schema above.
# 'public' + NULL owner_organization_id is today's global catalog — the
# default preserves every existing row's behavior with zero migration of
# existing data. 'private'/'internal' + an owner org scopes a listing to
# just that org's members (enforced in list_items()/get_item() below).
_MIGRATIONS: tuple[str, ...] = (
    "ALTER TABLE marketplace_items ADD COLUMN IF NOT EXISTS visibility VARCHAR(20) NOT NULL DEFAULT 'public'",
    "ALTER TABLE marketplace_items ADD COLUMN IF NOT EXISTS owner_organization_id UUID REFERENCES organizations(id) ON DELETE CASCADE",
    "ALTER TABLE marketplace_items ADD COLUMN IF NOT EXISTS created_by UUID",
    "ALTER TABLE marketplace_installs ADD COLUMN IF NOT EXISTS uninstalled_at TIMESTAMPTZ",
)

_ITEM_COLS = (
    "id, name, type, description, author, version, pricing, price_usd, tags, "
    "metadata, installs, rating, rating_count, verified, created_at, updated_at, "
    "visibility, owner_organization_id, created_by"
)


def _row_to_item(r: asyncpg.Record) -> dict[str, Any]:
    d = dict(r)
    d["price_usd"] = float(d["price_usd"])
    d["tags"] = list(d["tags"])
    if isinstance(d.get("metadata"), str):
        d["metadata"] = json.loads(d["metadata"])
    if d.get("owner_organization_id") is not None:
        d["owner_organization_id"] = str(d["owner_organization_id"])
    if d.get("created_by") is not None:
        d["created_by"] = str(d["created_by"])
    d.pop("deleted_at", None)
    return d


class PgMarketplaceStore:
    """PostgreSQL-backed store implementing the marketplace persistence contract."""

    backend = "postgres"

    def __init__(self, pool: asyncpg.Pool):
        self._pool = pool

    async def init(self) -> None:
        async with self._pool.acquire() as conn:
            await conn.execute(MARKETPLACE_SCHEMA)
            for stmt in _MIGRATIONS:
                await conn.execute(stmt)

    # ── Items ─────────────────────────────────────────────────────────────────
    # `viewer_org_id`, when given, additionally reveals that org's own
    # private/internal listings alongside the public catalog — it never
    # restricts the public catalog. Anonymous/no-org callers see only
    # visibility='public' rows, matching the pre-visibility-model behavior
    # exactly (zero regression for the common case). A private item outside
    # the viewer's org is treated as not-found (404, not 403) to avoid
    # leaking existence, same pattern as org-membership checks elsewhere.

    async def list_items(self, *, viewer_org_id: str | None = None) -> list[dict[str, Any]]:
        from app.core.cache import cached

        async def _load() -> list[dict[str, Any]]:
            async with self._pool.acquire() as conn:
                if viewer_org_id:
                    rows = await conn.fetch(
                        f"SELECT {_ITEM_COLS} FROM marketplace_items "
                        "WHERE deleted_at IS NULL AND (visibility='public' OR owner_organization_id=$1)",
                        uuid.UUID(str(viewer_org_id)),
                    )
                else:
                    rows = await conn.fetch(
                        f"SELECT {_ITEM_COLS} FROM marketplace_items "
                        "WHERE deleted_at IS NULL AND visibility='public'"
                    )
            return [_row_to_item(r) for r in rows]

        # High-read, low-write catalog — 60s cache per viewer scope,
        # dropped by every mutating method via invalidate_prefix("mkt:list").
        return await cached(f"mkt:list:{viewer_org_id or 'public'}", _load, ttl=60)

    async def get_item(self, item_id: str, *, viewer_org_id: str | None = None) -> dict[str, Any] | None:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                f"SELECT {_ITEM_COLS} FROM marketplace_items "
                "WHERE id=$1 AND deleted_at IS NULL",
                item_id,
            )
        if row is None:
            return None
        item = _row_to_item(row)
        if item["visibility"] != "public" and item.get("owner_organization_id") != viewer_org_id:
            return None
        return item

    async def upsert_item(self, item: dict[str, Any]) -> None:
        async with self._pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute(
                    """INSERT INTO marketplace_items
                         (id, name, type, description, author, version, pricing,
                          price_usd, tags, metadata, installs, rating, rating_count,
                          verified, created_at, updated_at, visibility, owner_organization_id, created_by)
                       VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18,$19)
                       ON CONFLICT (id) DO UPDATE SET
                         name=EXCLUDED.name, description=EXCLUDED.description,
                         version=EXCLUDED.version, pricing=EXCLUDED.pricing,
                         price_usd=EXCLUDED.price_usd, tags=EXCLUDED.tags,
                         metadata=EXCLUDED.metadata, installs=EXCLUDED.installs,
                         rating=EXCLUDED.rating, rating_count=EXCLUDED.rating_count,
                         verified=EXCLUDED.verified, updated_at=EXCLUDED.updated_at,
                         visibility=EXCLUDED.visibility, deleted_at=NULL""",
                    item["id"], item["name"], item["type"], item["description"],
                    item.get("author", "anonymous"), item["version"], item["pricing"],
                    item.get("price_usd", 0.0), item.get("tags", []),
                    json.dumps(item.get("metadata", {})),
                    item.get("installs", 0), item.get("rating", 0.0),
                    item.get("rating_count", 0), item.get("verified", False),
                    item.get("created_at", time.time()), item.get("updated_at", time.time()),
                    item.get("visibility", "public"),
                    uuid.UUID(str(item["owner_organization_id"])) if item.get("owner_organization_id") else None,
                    uuid.UUID(str(item["created_by"])) if item.get("created_by") else None,
                )
                # Version history (semantic versioning trail)
                await conn.execute(
                    "INSERT INTO marketplace_versions (item_id, version, changelog) "
                    "VALUES ($1,$2,$3) ON CONFLICT (item_id, version) DO NOTHING",
                    item["id"], item["version"],
                    item.get("metadata", {}).get("changelog"),
                )
        from app.core.cache import invalidate_prefix
        await invalidate_prefix("mkt:list")

    async def delete_item(self, item_id: str) -> bool:
        async with self._pool.acquire() as conn:
            result = await conn.execute(
                "UPDATE marketplace_items SET deleted_at=NOW() "
                "WHERE id=$1 AND deleted_at IS NULL",
                item_id,
            )
        if result != "UPDATE 0":
            from app.core.cache import invalidate_prefix
            await invalidate_prefix("mkt:list")
            return True
        return False

    async def record_install(
        self, item_id: str, *, org_id: str | None = None, user_email: str | None = None,
        version: str | None = None,
    ) -> dict[str, Any] | None:
        # Scoped when org_id is known — this is what actually activates the
        # RLS policy already declared on marketplace_installs (previously a
        # permanent no-op since nothing called acquire_scoped for it).
        # `version`, when given, overrides the audit row's recorded version
        # (used by InstallationPipeline.rollback_version — the item's
        # current catalog version and the version actually being installed
        # can differ during a rollback).
        if org_id:
            from app.core.db import acquire_scoped
            conn_cm = acquire_scoped(org_id)
        else:
            conn_cm = self._pool.acquire()

        async with conn_cm as conn:
            async with conn.transaction():
                row = await conn.fetchrow(
                    "UPDATE marketplace_items SET installs = installs + 1, updated_at=$2 "
                    "WHERE id=$1 AND deleted_at IS NULL "
                    f"RETURNING {_ITEM_COLS}",
                    item_id, time.time(),
                )
                if row is None:
                    return None
                await conn.execute(
                    "INSERT INTO marketplace_installs (item_id, organization_id, user_email, version) "
                    "VALUES ($1,$2,$3,$4)",
                    item_id, uuid.UUID(str(org_id)) if org_id else None, user_email, version or row["version"],
                )
        if org_id:
            try:
                from app.billing import get_usage_service
                await get_usage_service().record(
                    org_id, "marketplace_purchases", 1, ref_type="marketplace_item", ref_id=item_id,
                )
            except Exception:
                log.warning("marketplace usage record failed for org=%s", org_id, exc_info=True)
        from app.core.cache import invalidate_prefix
        await invalidate_prefix("mkt:list")
        return _row_to_item(row)

    # ── Reviews ───────────────────────────────────────────────────────────────

    async def add_review(self, review: dict[str, Any]) -> dict[str, Any]:
        async with self._pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute(
                    "INSERT INTO marketplace_reviews (id, item_id, rating, comment, reviewer, created_at) "
                    "VALUES ($1,$2,$3,$4,$5,$6)",
                    review["id"], review["listing_id"], review["rating"],
                    review.get("comment"), review.get("reviewer", "anonymous"),
                    review["created_at"],
                )
                stats = await conn.fetchrow(
                    "SELECT AVG(rating) AS avg, COUNT(*) AS n "
                    "FROM marketplace_reviews WHERE item_id=$1",
                    review["listing_id"],
                )
                await conn.execute(
                    "UPDATE marketplace_items SET rating=$2, rating_count=$3, updated_at=$4 "
                    "WHERE id=$1",
                    review["listing_id"], float(stats["avg"]), int(stats["n"]), time.time(),
                )
        from app.core.cache import invalidate_prefix
        await invalidate_prefix("mkt:list")
        return review

    async def list_reviews(self, item_id: str) -> list[dict[str, Any]]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT id, item_id AS listing_id, rating, comment, reviewer, created_at "
                "FROM marketplace_reviews WHERE item_id=$1 ORDER BY created_at DESC",
                item_id,
            )
        return [dict(r) for r in rows]

    # ── Version history ──────────────────────────────────────────────────────

    async def list_versions(self, item_id: str) -> list[dict[str, Any]]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT id, item_id, version, changelog, created_at "
                "FROM marketplace_versions WHERE item_id=$1 ORDER BY created_at DESC",
                item_id,
            )
        return [{**dict(r), "id": str(r["id"])} for r in rows]

    async def get_version(self, item_id: str, version: str) -> dict[str, Any] | None:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT id, item_id, version, changelog, created_at "
                "FROM marketplace_versions WHERE item_id=$1 AND version=$2",
                item_id, version,
            )
        if row is None:
            return None
        return {**dict(row), "id": str(row["id"])}

    async def count(self) -> int:
        async with self._pool.acquire() as conn:
            return await conn.fetchval(
                "SELECT COUNT(*) FROM marketplace_items WHERE deleted_at IS NULL"
            )


class JsonMarketplaceStore:
    """Original JSON-file store, kept as the no-database fallback (dev/tests)."""

    backend = "json"

    def __init__(self) -> None:
        self._dir = WORKSPACES / ".marketplace"
        self._dir.mkdir(parents=True, exist_ok=True)
        self._listings_file = self._dir / "listings.json"
        self._reviews_file  = self._dir / "reviews.json"
        self._store, self._reviews = self._load()

    def _load(self) -> tuple[dict, dict]:
        try:
            store   = json.loads(self._listings_file.read_text()) if self._listings_file.exists() else {}
            reviews = json.loads(self._reviews_file.read_text())  if self._reviews_file.exists()  else {}
            return store, reviews
        except Exception:
            return {}, {}

    def _save(self) -> None:
        try:
            self._listings_file.write_text(json.dumps(self._store, indent=2))
            self._reviews_file.write_text(json.dumps(self._reviews, indent=2))
        except Exception as exc:
            log.warning("marketplace json save failed: %s", exc)

    async def init(self) -> None:
        pass

    def _visible(self, item: dict[str, Any], viewer_org_id: str | None) -> bool:
        return item.get("visibility", "public") == "public" or item.get("owner_organization_id") == viewer_org_id

    async def list_items(self, *, viewer_org_id: str | None = None) -> list[dict[str, Any]]:
        return [i for i in self._store.values() if self._visible(i, viewer_org_id)]

    async def get_item(self, item_id: str, *, viewer_org_id: str | None = None) -> dict[str, Any] | None:
        item = self._store.get(item_id)
        if item is None or not self._visible(item, viewer_org_id):
            return None
        return item

    async def upsert_item(self, item: dict[str, Any]) -> None:
        self._store[item["id"]] = item
        self._save()

    async def delete_item(self, item_id: str) -> bool:
        existed = self._store.pop(item_id, None) is not None
        self._reviews.pop(item_id, None)
        if existed:
            self._save()
        return existed

    async def record_install(
        self, item_id: str, *, org_id: str | None = None, user_email: str | None = None,
        version: str | None = None,
    ) -> dict[str, Any] | None:
        item = self._store.get(item_id)
        if item is None:
            return None
        item["installs"] = item.get("installs", 0) + 1
        self._save()
        return item

    async def add_review(self, review: dict[str, Any]) -> dict[str, Any]:
        lid = review["listing_id"]
        self._reviews.setdefault(lid, []).append(review)
        ratings = [r["rating"] for r in self._reviews[lid]]
        self._store[lid]["rating"] = sum(ratings) / len(ratings)
        self._store[lid]["rating_count"] = len(ratings)
        self._save()
        return review

    async def list_reviews(self, item_id: str) -> list[dict[str, Any]]:
        return self._reviews.get(item_id, [])

    async def list_versions(self, item_id: str) -> list[dict[str, Any]]:
        item = self._store.get(item_id)
        if item is None:
            return []
        return [{"id": item_id, "item_id": item_id, "version": item["version"],
                  "changelog": item.get("metadata", {}).get("changelog"), "created_at": item.get("updated_at")}]

    async def get_version(self, item_id: str, version: str) -> dict[str, Any] | None:
        for v in await self.list_versions(item_id):
            if v["version"] == version:
                return v
        return None

    async def count(self) -> int:
        return len(self._store)


# ── Retired sample listings ──────────────────────────────────────────────────

# Earlier versions filled an empty marketplace with these four invented products,
# including made-up installs, ratings and prices. They are hidden on startup and
# never created again. Matching the author as well as the id, and requiring no
# owner, keeps a listing published by a user out of reach.
_SAMPLE_LISTINGS: dict[str, str] = {
    "listing-001": "axiom-labs",
    "listing-002": "designforge",
    "listing-003": "devops-guild",
    "listing-004": "nlp-collective",
}


async def retire_sample_listings(store: PgMarketplaceStore | JsonMarketplaceStore) -> int:
    """Hide the sample listings (a soft delete on PostgreSQL). Safe to repeat."""
    retired = 0
    for item_id, author in _SAMPLE_LISTINGS.items():
        item = await store.get_item(item_id)
        if (
            item is not None
            and item.get("author") == author
            and not item.get("owner_organization_id")
            and not item.get("created_by")
            and await store.delete_item(item_id)
        ):
            retired += 1
    return retired


# ── Singleton wiring ──────────────────────────────────────────────────────────

_store: PgMarketplaceStore | JsonMarketplaceStore | None = None


async def init_marketplace_store(pool: asyncpg.Pool | None) -> None:
    """Called from the lifespan: pick backend, create schema, hide old samples."""
    global _store
    _store = PgMarketplaceStore(pool) if pool is not None else JsonMarketplaceStore()
    await _store.init()
    retired = await retire_sample_listings(_store)
    if retired:
        log.info("marketplace: retired %d sample listing(s)", retired)


def get_marketplace_store() -> PgMarketplaceStore | JsonMarketplaceStore:
    """Return the active store; lazily falls back to JSON when lifespan hasn't run."""
    global _store
    if _store is None:
        _store = JsonMarketplaceStore()
    return _store
