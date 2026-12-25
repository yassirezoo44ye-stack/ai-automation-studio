"""
Scoped PostgreSQL Row Level Security — defense-in-depth for the tables
where a cross-tenant leak would matter most.

Deliberately narrow: RLS is enabled only on the tables listed in
_RLS_TABLES below, and the policy only restricts queries that explicitly set the `app.current_org_id`
session GUC via `app.core.db.acquire_scoped()`. Every other connection in
the app (the overwhelming majority of ~30 routers) never sets that GUC, so
RLS is a no-op for them — this is intentional. It adds a real database-level
guarantee for TenancyService/UsageService without rewriting how the rest of
the app talks to Postgres.

FORCE ROW LEVEL SECURITY is required because the app's own DB role owns
these tables (it ran the CREATE TABLE statements) — Postgres exempts table
owners from RLS by default, so without FORCE the policy would silently do
nothing for the app's own connections.
"""
from __future__ import annotations

import logging
import re

import asyncpg

log = logging.getLogger(__name__)

# (table, org_id_column) — organizations uses its own `id` as the tenant key.
# invoice_items and coupons/subscription_plans are deliberately excluded:
# invoice_items is a child row always accessed by joining through
# invoices.organization_id (which is RLS'd), and coupons/subscription_plans
# are global catalogs, not tenant data.
_RLS_TABLES: tuple[tuple[str, str], ...] = (
    ("organizations", "id"),
    ("organization_members", "organization_id"),
    ("teams", "organization_id"),
    ("usage_records", "organization_id"),
    ("marketplace_installs", "organization_id"),
    ("api_keys", "organization_id"),
    ("invoices", "organization_id"),
    ("payments", "organization_id"),
    ("payment_methods", "organization_id"),
    ("credits", "organization_id"),
    ("billing_events", "organization_id"),
    ("marketplace_downloads", "organization_id"),
    ("plugin_installations", "organization_id"),
    ("sandbox_workers", "organization_id"),
    ("sandbox_events", "organization_id"),
    ("chat_messages", "organization_id"),
    # App Builder — scoped in migration 010; listed here so enable_scoped_rls()
    # can re-apply on any boot that runs before migration 010 has set them.
    ("app_builder_apps", "organization_id"),
    ("app_builder_versions", "organization_id"),
    # Automation — Phase 5 Gate 3
    ("automation_definitions", "organization_id"),
    ("automation_runs", "organization_id"),
    ("automation_run_steps", "organization_id"),
    ("automation_approvals", "organization_id"),
    # Multi-Device Control
    ("devices", "organization_id"),
    ("device_enrollment_tokens", "organization_id"),
    ("device_control_sessions", "organization_id"),
    ("device_session_authorizations", "organization_id"),
    # Flow Next — Discover (Phase 1)
    ("flow_creations", "organization_id"),
    ("flow_creation_interactions", "organization_id"),
    # SaaS Factory
    ("saas_factory_projects", "org_id"),
)


async def _apply_org_policy(conn: asyncpg.Connection, table: str, col: str) -> None:
    """Turn on RLS for one table. `table` and `col` must be trusted identifiers."""
    await conn.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    await conn.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    await conn.execute(f"DROP POLICY IF EXISTS org_scoped ON {table}")
    # nullif(...,'') matters: a pooled connection that has EVER run
    # acquire_scoped() has "touched" this custom GUC, so Postgres
    # resets it to '' (not NULL) once the SET LOCAL transaction
    # ends. A plain, never-scoped connection still reads NULL. The
    # policy must treat both the same as "unscoped" or a later
    # unscoped query on a reused connection gets `''::uuid` and
    # every query on that connection starts erroring.
    await conn.execute(f"""
        CREATE POLICY org_scoped ON {table}
        USING (
            nullif(current_setting('app.current_org_id', true), '') IS NULL
            OR {col} = nullif(current_setting('app.current_org_id', true), '')::uuid
        )
        WITH CHECK (
            nullif(current_setting('app.current_org_id', true), '') IS NULL
            OR {col} = nullif(current_setting('app.current_org_id', true), '')::uuid
        )
    """)


async def _add_backup_policy(conn: asyncpg.Connection, table: str) -> None:
    await conn.execute(f"DROP POLICY IF EXISTS flow_backup_read ON {table}")
    await conn.execute(
        f"CREATE POLICY flow_backup_read ON {table} FOR SELECT "
        "USING (current_setting('app.backup_read', true) = 'on')"
    )


async def enable_backup_read(conn: asyncpg.Connection) -> None:
    """Let the nightly backup read every tenant table (scripts/backup/db_backup.sh).

    FORCE ROW LEVEL SECURITY applies to the table owner too, and the managed
    database has no role that may bypass it, so without this a dump fails or
    leaves tables empty. The policy is read-only and takes effect only on a
    connection that turns app.backup_read on, which the application never does.
    """
    tables = await conn.fetch(
        """
        SELECT format('%I.%I', n.nspname, c.relname) AS name
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') AND c.relrowsecurity
          AND pg_has_role(c.relowner, 'usage')
          AND NOT EXISTS (SELECT 1 FROM pg_policy p WHERE p.polrelid = c.oid AND p.polname = 'flow_backup_read')
        """
    )
    for row in tables:
        try:
            async with conn.transaction():
                await _add_backup_policy(conn, row["name"])
        except Exception:
            log.warning("RLS: no backup policy on %s (continuing)", row["name"], exc_info=True)


# Tables App Builder creates for each generated app: ab_<12 hex of app id>_<entity>
_APP_TABLE = re.compile(r"ab_[0-9a-f]{12}_[a-z][a-z0-9_]*")


async def protect_app_table(conn: asyncpg.Connection, table: str) -> None:
    """Same tenant policy, for one table that belongs to a generated app."""
    if not _APP_TABLE.fullmatch(table):
        raise ValueError("not a generated app table")
    async with conn.transaction():
        await _apply_org_policy(conn, table, "organization_id")
        await _add_backup_policy(conn, table)


async def app_tables_rls(conn: asyncpg.Connection, app_id: str | None = None) -> dict[str, bool]:
    """Generated app tables and whether each one really has the policy in force."""
    rows = await conn.fetch(
        """
        SELECT c.relname AS name,
               c.relrowsecurity AND c.relforcerowsecurity AND EXISTS (
                   SELECT 1 FROM pg_policy p WHERE p.polrelid = c.oid AND p.polname = 'org_scoped'
               ) AS protected
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND c.relkind = 'r' AND c.relname ~ $1
        """,
        f"^ab_{app_id.replace('-', '')[:12]}_" if app_id else "^ab_[0-9a-f]{12}_",
    )
    return {row["name"]: row["protected"] for row in rows}


async def enable_scoped_rls(conn: asyncpg.Connection) -> None:
    """
    Idempotent: safe to run on every boot. Skips tables that don't exist yet
    (e.g. a fresh install where a later migration hasn't run) rather than
    failing startup over an optional hardening step.
    """
    for table, col in _RLS_TABLES:
        exists = await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM information_schema.tables "
            "WHERE table_schema='public' AND table_name=$1)",
            table,
        )
        if not exists:
            log.warning("RLS: table %s does not exist yet, skipping", table)
            continue
        try:
            await _apply_org_policy(conn, table, col)
        except Exception:
            log.warning("RLS: failed to enable on %s (continuing)", table, exc_info=True)
    log.info("scoped RLS initialised on %d tables", len(_RLS_TABLES))

    # Apps generated before their tables were protected at creation time.
    for table, protected in (await app_tables_rls(conn)).items():
        if not protected:
            try:
                await protect_app_table(conn, table)
            except Exception:
                log.warning("RLS: failed to enable on %s (continuing)", table, exc_info=True)
