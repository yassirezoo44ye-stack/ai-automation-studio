"""
FastAPI application factory.
Centralises app creation, middleware, lifespan, static files, and router registration
so the entry point (app_main.py or main.py) stays lean.
"""
import asyncio
import logging
import os
from contextlib import asynccontextmanager

import stripe
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.gzip import GZipMiddleware

from app.core.auth import extract_auth_credentials, verify_token
from app.core.child_env import protect_server_process
from app.core.api_keys import extract_raw_api_key, has_api_key_header, validate_api_key
from app.integrations.social.oauth_handoff import is_public_social_oauth_request
from app.routers.integrations_oauth import is_public_integration_request
from app.core.config import (
    APP_URL, DATABASE_URL, DIST_DIR, EXTRA_CORS_ORIGINS, FRONTEND_URL, PUBLIC_PREFIXES, WORKSPACES,
)
from app.core.db import init_db, set_pool, get_pool, create_bounded_pool, PoolExhausted, ensure_agents_table, ensure_tasks_table, ensure_audit_table
from app.core.logging import configure_logging
from app.core.middleware import AccessLogMiddleware, RequestIdMiddleware, UploadBodySizeLimitMiddleware
from app.core.maintenance import maintenance_loop, process_cleanup_loop, record_error
from app.core.rate_limit import _real_ip, check_rate_limit
from app.billing import QuotaExceeded
from app.runtime import registry as runtime_registry
from app.runtime import capabilities as runtime_capabilities
from app.routers import (
    agents, build, chat, design, health, inference, package, projects,
    runtime, social, stats, subscriptions, tasks, youtube,
)
from app.routers import auth_users
from app.routers import orchestrator as orchestrator_router
from app.routers import runtime_api as runtime_api_router
from app.routers import commands_api as commands_api_router
from app.routers import kernel_api as kernel_api_router
from app.routers import agent_os_api as agent_os_api_router
from app.routers import planning_api   as planning_api_router
from app.routers import diagnostics_api as diagnostics_api_router
from app.routers import marketplace      as marketplace_router
from app.routers import arabic_api       as arabic_api_router
from app.routers import workflow_api     as workflow_api_router
from app.routers import jobs_api         as jobs_api_router
from app.routers import api_keys_router  as api_keys_router_mod
from app.routers import ws               as ws_router
from app.routers import metrics          as metrics_router
from app.routers import organizations    as organizations_router
from app.routers import usage_api        as usage_api_router
from app.routers import org_billing      as org_billing_router
from app.routers import ai_router_api    as ai_router_api_router
from app.routers import events_api       as events_api_router
from app.routers import plugins          as plugins_router
from app.routers import sandbox          as sandbox_router
from app.routers import notifications    as notifications_router
from app.routers import team_chat        as team_chat_router
from app.routers import integrations     as integrations_router
from app.routers import app_builder      as app_builder_router
from app.routers import ws_ticket        as ws_ticket_router
from app.routers import training         as training_router
from app.training.shorts_endpoint import router as shorts_router
from app.training.saved_shorts import router as saved_shorts_router
from app.cinema.router import router as cinema_router
from app.routers import library          as library_router
from app.routers import study_library    as study_library_router
from app.routers import study_workflows  as study_workflows_router
# Business Lab — Plan & Validation Engine
from app.routers import business_plans   as business_plans_router
# Automation — Phase 5 Gate 3
from app.core.workflow import automation_api     as automation_api_router
from app.core.workflow import automation_webhooks as automation_webhooks_router
# Multi-Device Control
from app.routers import devices          as devices_router
from app.routers import ws_device        as ws_device_router
# Flow Next — Discover (Phase 1)
from app.routers import discover         as discover_router
# Lead Engine
from app.routers import careers          as careers_router
from app.routers import leads            as leads_router
from app.routers import pilot_requests   as pilot_requests_router
# SaaS Factory
from app.routers import saas_factory     as saas_factory_router
# Social Publisher — Phase 1
from app.routers import social_publisher as social_publisher_router
# Attribution
from app.routers import attribution      as attribution_router

stripe.api_key = os.getenv("STRIPE_SECRET_KEY", "")


# ── Lifespan ──────────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Before anything can start a child process that runs project code.
    protect_server_process()
    # Pool sizing is env-tunable so multiple instances can share a Postgres
    # connection budget (e.g. Render starter Postgres allows ~97 connections:
    # DB_POOL_MAX per instance × instance count must stay below that).
    # command_timeout bounds every query — a runaway query fails loudly
    # instead of holding a connection forever. asyncpg also caches prepared
    # statements per connection automatically; no extra layer needed.
    # BoundedPool: every acquire() waits at most DB_ACQUIRE_TIMEOUT_S, so a
    # saturated pool sheds requests with 503 instead of hanging them forever.
    pool = await create_bounded_pool(
        DATABASE_URL,
        min_size=int(os.getenv("DB_POOL_MIN", "2")),
        max_size=int(os.getenv("DB_POOL_MAX", "10")),
        command_timeout=float(os.getenv("DB_COMMAND_TIMEOUT_S", "60")),
    )
    set_pool(pool)
    async with pool.acquire() as conn:
        await init_db(conn)
    await ensure_agents_table()
    await ensure_tasks_table()
    await ensure_audit_table()
    from app.core.project_plans import init_schema as init_project_plans_schema
    async with pool.acquire() as conn:
        await init_project_plans_schema(conn)
    WORKSPACES.mkdir(exist_ok=True)
    DIST_DIR.mkdir(exist_ok=True)
    (DIST_DIR / "zips").mkdir(exist_ok=True)
    await runtime_registry.discover()
    runtime_capabilities.compute()
    # Initialize AI Platform with DB pool
    from app.core.ai.platform import platform as ai_platform
    ai_platform.init(pool)
    maintenance_task = asyncio.create_task(maintenance_loop())
    cleanup_task     = asyncio.create_task(process_cleanup_loop())

    # ── Enterprise multi-tenancy + usage + org-billing schemas ─────────────
    from app.tenancy import init_tenancy_schema
    from app.billing import (
        init_usage_schema, init_subscription_plans_schema, init_invoices_schema,
        init_payment_methods_schema, init_billing_events_schema,
        init_coupons_schema, init_credits_schema, get_plan_service,
    )
    from app.billing.subscriptions import init_org_subscriptions_schema
    from app.core.api_keys import init_api_keys_schema
    async with pool.acquire() as conn:
        await init_tenancy_schema(conn)
        await init_subscription_plans_schema(conn)
        await init_usage_schema(conn)
        await init_org_subscriptions_schema(conn)
        await init_api_keys_schema(conn)
        await init_invoices_schema(conn)
        await init_payment_methods_schema(conn)
        await init_billing_events_schema(conn)
        await init_coupons_schema(conn)
        await init_credits_schema(conn)
    await get_plan_service(pool).refresh_cache()

    # Cross-instance cache coherence: when any instance edits the plan
    # catalog (PlanService.update_plan publishes "plans:catalog"), every
    # instance reloads its in-process plan cache. role_permissions needs no
    # equivalent — it's seeded at startup and never mutated at runtime.
    from app.core.cache import on_invalidate

    async def _refresh_plans(_key: str) -> None:
        await get_plan_service(pool).refresh_cache()

    await on_invalidate("plans:", _refresh_plans)

    # ── Generic idempotency layer (app/core/idempotency.py) — no FK
    # references to anything else, safe to init anywhere in this sequence.
    from app.core.idempotency import init_idempotency_schema
    async with pool.acquire() as conn:
        await init_idempotency_schema(conn)

    # ── AI Gateway persistence — conversations/messages/memory/prompts, then
    # the usage ledger (references ai_conversations — must run after it) and
    # organizations (tenancy block above)/users (init_db above). See
    # docs/AI_ENTRY_POINT_UNIFICATION_AUDIT.md §7.3/§8 P0.
    from app.ai import init_ai_gateway_schema, init_ai_usage_schema
    async with pool.acquire() as conn:
        await init_ai_gateway_schema(conn)
        await init_ai_usage_schema(conn)

    # ── Package artifacts (ownership-scoped build downloads) ───────────────
    from app.routers.package import init_package_artifacts_schema
    async with pool.acquire() as conn:
        await init_package_artifacts_schema(conn)

    # ── Marketplace store (PostgreSQL primary, JSON fallback) ──────────────
    from app.marketplace import init_marketplace_store
    await init_marketplace_store(pool)

    # ── Production Marketplace: categories/publishers/dependencies/assets/
    # changelog/downloads. Publishers must init after marketplace_items
    # exists (it ALTERs that table to add publisher_id) — init_marketplace_
    # store already ran above, so ordering is safe.
    from app.marketplace import (
        init_categories_schema, init_publishers_schema, init_dependencies_schema,
        init_assets_schema, init_changelog_schema, init_downloads_schema,
    )
    async with pool.acquire() as conn:
        await init_categories_schema(conn)
        await init_publishers_schema(conn)
        await init_dependencies_schema(conn)
        await init_assets_schema(conn)
        await init_changelog_schema(conn)
        await init_downloads_schema(conn)

    # ── Plugin SDK & Extension Framework — references marketplace_items,
    # so must init after the marketplace block above.
    from app.plugins import init_plugins_schema
    async with pool.acquire() as conn:
        await init_plugins_schema(conn)

    # ── Agent Sandbox — references plugin_installations, so must init
    # after the Plugin SDK block above.
    from app.sandbox import init_sandbox_schema
    async with pool.acquire() as conn:
        await init_sandbox_schema(conn)

    # ── Alerting — references organizations, so must init after tenancy ────
    from app.services.alerting import init_alert_schema
    async with pool.acquire() as conn:
        await init_alert_schema(conn)

    # ── Integration SDK — references organizations/users ────────────────────
    from app.integrations import init_integrations_schema
    async with pool.acquire() as conn:
        await init_integrations_schema(conn)

    # ── Scoped Row Level Security (defense-in-depth on tenancy tables) ─────
    from app.tenancy import enable_scoped_rls
    async with pool.acquire() as conn:
        await enable_scoped_rls(conn)

    # ── AI Business App Builder — tables + async columns + role permissions ──
    from migrations.versions.app_builder_schema import upgrade as init_app_builder_schema
    from migrations.versions.app_builder_async_schema import upgrade as init_app_builder_async_schema
    async with pool.acquire() as conn:
        await init_app_builder_schema(conn)
        # Migration 010 — adds async build columns, fixes CHECK constraint,
        # and enables RLS on both App Builder tables. Idempotent.
        await init_app_builder_async_schema(conn)
        # Seed app_builder permissions for manager and developer roles so they
        # can build apps without needing full-wildcard admin rights.
        for role, extra_perms in [
            ("manager",   [("app_builder", "create"), ("app_builder", "read"),
                           ("app_builder", "update")]),
            ("developer", [("app_builder", "create"), ("app_builder", "read"),
                           ("app_builder", "update")]),
            ("operator",  [("app_builder", "read")]),
            ("viewer",    [("app_builder", "read")]),
        ]:
            for resource, action in extra_perms:
                await conn.execute(
                    "INSERT INTO role_permissions (role, resource, action) VALUES ($1,$2,$3) "
                    "ON CONFLICT DO NOTHING",
                    role, resource, action,
                )

    # ── Automation — schema init + startup recovery ──────────────────────────
    from app.core.workflow.automation_schema import (
        init_automation_schema, mark_interrupted_runs,
    )
    async with pool.acquire() as conn:
        await init_automation_schema(conn)
    await mark_interrupted_runs()

    # ── Business Lab — Plan & Validation Engine ─────────────────────────────────
    from app.core.business.schema import (
        ensure_business_plans_schema, mark_interrupted_business_plans,
    )
    async with pool.acquire() as conn:
        await ensure_business_plans_schema(conn)
    await mark_interrupted_business_plans()

    # ── Training Studio — references organizations/projects/users ────────────
    from app.training import init_training_schema
    async with pool.acquire() as conn:
        await init_training_schema(conn)

    # ── Flow Video (Cinema Studio) — references organizations/users ──────────
    from app.cinema.store import init_cinema_schema
    async with pool.acquire() as conn:
        await init_cinema_schema(conn)

    # ── Flow Library — references organizations/users ─────────────────────────
    from app.library import init_library_schema
    async with pool.acquire() as conn:
        await init_library_schema(conn)

    from app.study.schema import init_study_schema
    async with pool.acquire() as conn:
        await init_study_schema(conn)

    # ── Multi-Device Control schema ──────────────────────────────────────────
    from app.services.device_control_schema import init_device_control_schema
    async with pool.acquire() as conn:
        await init_device_control_schema(conn)

    # ── Flow Next — Discover (Phase 1) ──────────────────────────────────────────
    from app.routers.discover import init_flow_creations_schema
    async with pool.acquire() as conn:
        await init_flow_creations_schema(conn)

    # ── Social Publisher — Phase 1 schema (migration 014) ────────────────────
    from app.routers.social_publisher import init_social_publisher_schema
    async with pool.acquire() as conn:
        await init_social_publisher_schema(conn)
    from app.study.workflows import init_study_workflow_schema
    async with pool.acquire() as conn:
        await init_study_workflow_schema(conn)

    # Private career assistant: schema only; Gmail sync is opt-in per user.
    from app.core.careers.schema import init_careers_schema
    from app.core.careers.service import scheduler as career_scheduler
    async with pool.acquire() as conn:
        await init_careers_schema(conn)

    # ── Lead Engine ─────────────────────────────────────────────────────────
    from app.core.leads.schema import init_leads_schema
    from app.core.leads.service import init_lead_service
    async with pool.acquire() as conn:
        await init_leads_schema(conn)
    init_lead_service(pool)
    async with pool.acquire() as conn:
        for role, action in [
            ("manager",   "read"),  ("manager",   "write"),
            ("developer", "read"),  ("developer", "write"),
            ("operator",  "read"),
            ("viewer",    "read"),
        ]:
            await conn.execute(
                "INSERT INTO role_permissions (role, resource, action) VALUES ($1,$2,$3) "
                "ON CONFLICT DO NOTHING",
                role, "leads", action,
            )

    # ── SaaS Factory — pipeline + DB schema ─────────────────────────────────
    from app.saas_factory import init_saas_factory_schema
    async with pool.acquire() as conn:
        await init_saas_factory_schema(conn)

    # ── Attribution — anonymous funnel measurement ────────────────────────────
    from app.attribution_schema import init_attribution_schema
    async with pool.acquire() as conn:
        await init_attribution_schema(conn)

    # ── Backups — must come after every schema above has created its tables ───
    from app.tenancy import enable_backup_read
    async with pool.acquire() as conn:
        await enable_backup_read(conn)

    # ── Multi-Device Control AgentOS tools ────────────────────────────────────
    # Importing this module registers all five device_control_* tools into the
    # global tool registry via the @tool() decorator. Must happen AFTER the DB
    # pool and schema are initialised (tools need the service layer at call time,
    # not at import time, but we register early so the kernel can discover them).
    import app.ai.tools_device_control  # noqa: F401 — side-effect import
    # search_web: the external-source tool the builtin research/analysis
    # agents are configured with (free: Wikipedia, or Brave with a key).
    import app.ai.tools_research  # noqa: F401 — side-effect import

    # ── Event bus (Redis Streams when available) ────────────────────────────
    from app.core.events import get_event_bus
    await get_event_bus().connect()

    # ── Notification Center — dispatcher subscribes to the event bus above
    # and turns workflow/agent/billing/marketplace/deployment/org/job events
    # into persisted, per-user notifications (see app/core/notifications/).
    from app.core.notifications import wire_notification_dispatcher
    wire_notification_dispatcher()

    # ── Redis cache adapter ─────────────────────────────────────────────────
    from app.core.cache import get_redis
    cache = await get_redis()

    # ── Presence — heartbeat online/offline tracking, pub/sub fan-out to
    # org-mates over the notifications socket above (app/core/presence/).
    from app.core.presence import wire_presence_fanout
    await wire_presence_fanout()

    # ── AgentOS liveness — bridges agent.started/agent.finished onto the
    # /ws/system broadcast so the AgentOS UI updates live (app/agents/liveness.py).
    from app.agents.liveness import wire_agent_liveness
    wire_agent_liveness()

    # ── Background job queue (Redis-backed when available) ──────────────────
    from app.core.jobs import get_job_queue
    get_job_queue(cache=cache)
    if not get_job_queue().durable:
        # In-memory queue: jobs queued before this start are gone.
        from app.core.workflow.automation_schema import mark_lost_pending_runs
        await mark_lost_pending_runs()

    # ── Register App Builder background job handler ────────────────────────
    # Must run AFTER the job queue is initialised with get_job_queue(cache=cache)
    # above — the import of get_job_queue must be visible before the call site
    # (UnboundLocalError otherwise: Python sees the local import at line above
    # and treats the name as local throughout the enclosing function scope).
    from app.services.app_builder import get_app_builder_service as _get_abs
    _abs_svc = _get_abs()
    get_job_queue().register_handler(
        "app_builder.build", _abs_svc.build_job_handler
    )
    # ── Automation job handlers (Phase 5 Gate 3) ──────────────────────────────
    from app.core.workflow.automation_scheduler import (
        handle_manual_trigger, handle_webhook_trigger, handle_schedule_trigger,
        start_scheduler,
    )
    get_job_queue().register_handler("automation.trigger.manual",   handle_manual_trigger)
    get_job_queue().register_handler("automation.trigger.webhook",  handle_webhook_trigger)
    get_job_queue().register_handler("automation.trigger.schedule", handle_schedule_trigger)
    # Seed automation permissions for existing roles
    async with pool.acquire() as conn:
        for role, resource, action in [
            ("manager",   "automation", "read"),
            ("manager",   "automation", "write"),
            ("developer", "automation", "read"),
            ("developer", "automation", "write"),
            ("operator",  "automation", "read"),
            ("viewer",    "automation", "read"),
        ]:
            await conn.execute(
                "INSERT INTO role_permissions (role, resource, action) VALUES ($1,$2,$3) "
                "ON CONFLICT DO NOTHING",
                role, resource, action,
            )
    # Recover builds that were interrupted by a server restart.  The job
    # queue only re-dispatches PENDING jobs — RUNNING jobs from the previous
    # process are orphaned.  This marks any app that has been stuck in
    # 'building' for longer than the stale thresholds as 'failed' so the
    # user can trigger a retry rather than waiting forever.
    await _abs_svc.recover_stale_builds()
    start_scheduler()

    # ── Integration SDK — register the example provider + health probe.
    # No real third-party provider is registered here (see
    # app/integrations/examples/ — the example needs no external account).
    from app.integrations import get_integration_registry
    from app.integrations.examples.webhook_relay_provider import WebhookRelayProvider
    from app.integrations.sync_engine import get_sync_engine
    from app.integrations.health import register_integration_health_probe
    get_integration_registry().register(WebhookRelayProvider())
    # Telegram, n8n and GitHub: sends are dry runs unless the caller confirms.
    from app.integrations.n8n_provider import N8nProvider
    from app.integrations.telegram_provider import TelegramProvider
    get_integration_registry().register(TelegramProvider())
    get_integration_registry().register(N8nProvider())
    from app.integrations.github_provider import GitHubProvider
    get_integration_registry().register(GitHubProvider())
    from app.integrations.google_provider import GoogleProvider
    get_integration_registry().register(GoogleProvider())
    get_sync_engine(pool).start()
    register_integration_health_probe()

    # ── Agent Sandbox — dedicated crash-ratio health probe (distinct from
    # the coarse "plugin_loader" active-instance probe registered above).
    from app.sandbox import register_sandbox_health_probe
    register_sandbox_health_probe()

    # ── Autonomous background services ──────────────────────────────────────
    from app.services.registry import get_service_registry
    svc_registry = get_service_registry()
    svc_registry.start_all()

    # ── Observability metrics bridges (AI/workflow/marketplace/billing) ──────
    from app.core.observability.config import get_observability_config
    if get_observability_config().metrics_enabled:
        from app.core.observability.bridges import wire_all as wire_metrics_bridges
        wire_metrics_bridges()

    # ── Semantic memory — initialize pgvector tier ──────────────────────────
    from app.memory.semantic import get_semantic_memory
    await get_semantic_memory(pool=pool)

    # ── Arabic NLU — wire gateway if available ───────────────────────────────
    from app.ai.arabic_nlu import get_arabic_nlu
    try:
        from app.ai.gateway import get_gateway
        get_arabic_nlu(gateway=get_gateway())
    except Exception:
        get_arabic_nlu()  # heuristic-only mode

    # ── Boot AgentKernel (registers health probes via observability layer) ──
    from app.agents.kernel import get_agent_kernel
    get_agent_kernel()   # ensures boot() is called once

    # ── Register DB health probe ────────────────────────────────────────────
    from app.core.observability.health import get_health_registry, HealthStatus, ProbeResult
    async def probe_db() -> ProbeResult:
        try:
            p = get_pool()
            async with p.acquire() as conn:
                await conn.fetchval("SELECT 1")
            return ProbeResult(name="database", status=HealthStatus.HEALTHY,
                               message="PostgreSQL OK")
        except Exception as exc:
            return ProbeResult(name="database", status=HealthStatus.UNHEALTHY,
                               message=str(exc))
    get_health_registry().register("database", probe_db, critical=True, timeout_s=5.0)

    career_task = asyncio.create_task(career_scheduler(pool))
    from app.saas_factory.pipeline import get_pipeline as get_saas_pipeline
    from app.saas_factory.recovery import recovery_loop as saas_recovery_loop
    saas_pipeline = get_saas_pipeline()
    saas_recovery_task = asyncio.create_task(saas_recovery_loop(pool))
    from app.core.project_runs import ProjectRunWorker
    project_run_worker = ProjectRunWorker(pool)
    await project_run_worker.start()
    async def probe_project_runs() -> ProbeResult:
        alive = (project_run_worker.loop_task is not None and not project_run_worker.loop_task.done()
                 and project_run_worker.last_error is None)
        return ProbeResult(name="project_plan_runs", status=HealthStatus.HEALTHY if alive else HealthStatus.UNHEALTHY,
                           message="PostgreSQL task-run worker active" if alive else "Task-run worker stopped")
    get_health_registry().register("project_plan_runs", probe_project_runs, critical=False, timeout_s=5.0)
    health.startup_complete = True
    try:
        yield
    finally:
        saas_recovery_task.cancel()
        await asyncio.gather(saas_recovery_task, return_exceptions=True)
        await saas_pipeline.shutdown()
        await _abs_svc.shutdown()
        await project_run_worker.stop()

    # ── Shutdown ────────────────────────────────────────────────────────────
    from app.core.workflow.automation_scheduler import stop_scheduler
    await stop_scheduler()
    svc_registry.stop_all()
    career_task.cancel()
    try:
        await career_task
    except asyncio.CancelledError:
        pass
    maintenance_task.cancel()
    cleanup_task.cancel()
    await pool.close()


# ── Middleware ─────────────────────────────────────────────────────────────────

class HTTPSRedirectBehindProxyMiddleware:
    """Pure-ASGI: when the TLS-terminating proxy (Render/Vercel) reports that
    the client used plain HTTP (X-Forwarded-Proto: http), answer with a 308
    to the https:// URL instead of serving the request. Requests without the
    header (container health checks, local runs, tests) pass through, and
    nothing happens in development."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            from app.core.config import is_development
            headers = dict(scope.get("headers") or [])
            proto = headers.get(b"x-forwarded-proto", b"").split(b",")[0].strip().lower()
            host = headers.get(b"host", b"").decode("latin-1")
            if proto == b"http" and host and not is_development():
                qs = scope.get("query_string", b"").decode("latin-1")
                url = f"https://{host}{scope.get('path', '/')}" + (f"?{qs}" if qs else "")
                await send({"type": "http.response.start", "status": 308,
                            "headers": [(b"location", url.encode("latin-1")),
                                        (b"content-length", b"0")]})
                await send({"type": "http.response.body", "body": b""})
                return
        await self.app(scope, receive, send)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
        # HSTS: 1 year, include subdomains — tells browsers to always use HTTPS.
        response.headers["Strict-Transport-Security"] = (
            "max-age=31536000; includeSubDomains"
        )
        # unsafe-eval removed. unsafe-inline kept for Vite-injected styles (style-src only).
        # script-src does not include unsafe-inline — Vite bundles all JS externally.
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self' https://js.stripe.com; "
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "img-src 'self' data: https:; "
            "connect-src 'self' https://api.stripe.com https://checkout.stripe.com; "
            "frame-src https://checkout.stripe.com https://js.stripe.com blob:; "
            "font-src 'self' data: https://fonts.gstatic.com; "
            "media-src 'self' blob:;"
        )
        return response


# ── App factory ───────────────────────────────────────────────────────────────

def create_app() -> FastAPI:
    configure_logging(level=os.getenv("LOG_LEVEL", "INFO"))
    # Interactive API docs and the OpenAPI schema map every endpoint for an
    # attacker; serve them only in development (ENVIRONMENT unset = production).
    from app.core.config import is_development as _is_dev
    _docs = _is_dev()
    app = FastAPI(
        title="Flow", version="1.0.0", lifespan=lifespan,
        docs_url="/docs" if _docs else None,
        redoc_url="/redoc" if _docs else None,
        openapi_url="/openapi.json" if _docs else None,
    )

    # ── OpenTelemetry — auto-instruments HTTP request/response spans.
    # get_tracer() (app/core/observability/tracer.py) sets the global
    # TracerProvider before this runs, so these auto-created spans land in
    # the same ring buffer /api/diagnostics/traces* already reads from —
    # one tracer, not a second parallel one. Gated by ObservabilityConfig
    # (default on) so it can be disabled without a code change.
    from app.core.observability.config import get_observability_config
    # Per-request HTTP spans are on by default only when an OTLP exporter is
    # configured (see ObservabilityConfig.http_tracing_enabled).
    if get_observability_config().http_tracing_enabled:
        from app.core.observability.tracer import get_tracer
        get_tracer()  # registers the global TracerProvider first
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
        FastAPIInstrumentor.instrument_app(app)

    # ── Exception handlers ──────────────────────────────────────────────────
    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError):
        errors = exc.errors()
        detail = "; ".join(
            f"{' -> '.join(str(loc) for loc in e['loc'])}: {e['msg']}" for e in errors
        )
        # Pydantic puts the raw exception object (e.g. the ValueError a
        # field_validator raised) in ctx, which json.dumps can't serialize.
        # Never reflect request inputs (passwords/tokens or whole models) or
        # exception context into validation responses or browser diagnostics.
        safe_errors = [{k: e[k] for k in ("type", "loc", "msg") if k in e} for e in errors]
        return JSONResponse(status_code=422, content={"detail": detail, "errors": safe_errors})

    @app.exception_handler(QuotaExceeded)
    async def quota_exceeded_handler(request: Request, exc: QuotaExceeded):
        return JSONResponse(
            status_code=429,
            content={
                "detail": str(exc), "error": "quota_exceeded",
                "metric": exc.metric, "used": exc.used, "limit": exc.limit,
            },
            headers={"Retry-After": "60"},
        )

    from app.core.reliability import BulkheadFull

    @app.exception_handler(BulkheadFull)
    async def bulkhead_full_handler(request: Request, exc: BulkheadFull):
        # Load shed, not failure: the endpoint's concurrency ceiling is
        # reached — tell the client to retry instead of queueing behind a
        # possibly-stalled dependency.
        return JSONResponse(
            status_code=503,
            content={
                "detail": f"Server is at capacity for this operation ({exc.name}) — retry shortly.",
                "error": "bulkhead_saturated",
            },
            headers={"Retry-After": str(exc.retry_after_s)},
        )

    @app.exception_handler(PoolExhausted)
    async def pool_exhausted_handler(request: Request, exc: PoolExhausted):
        # Every pooled DB connection stayed busy for DB_ACQUIRE_TIMEOUT_S:
        # load shed, like a full bulkhead, not a bug in this request.
        record_error("db")
        return JSONResponse(
            status_code=503,
            content={"detail": "Server is busy — retry shortly.", "error": "db_pool_exhausted"},
            headers={"Retry-After": "2"},
        )

    @app.exception_handler(Exception)
    async def unhandled_error_handler(request: Request, exc: Exception):
        import asyncpg as _asyncpg
        category = "db" if isinstance(exc, (_asyncpg.exceptions.PostgresError, OSError)) else "app"
        record_error(category)
        # Exception messages and attacker-controlled paths can contain secrets,
        # SQL values or injected log lines. Retain only non-sensitive metadata.
        logging.getLogger(__name__).error("Unhandled server error", extra={
            "error_type": type(exc).__name__, "category": category,
        })
        return JSONResponse(status_code=500, content={"detail": "Internal server error"},
                            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})

    # ── Tenant context (single source of truth for X-Organization-Id) ──────
    # Extracts the header once into request.state.org_id. This never grants
    # or denies anything — real membership enforcement stays entirely in
    # OrgContext/org_context (app/tenancy/context.py), which does its own DB
    # check. This middleware only avoids re-parsing the same header in every
    # place that wants the raw org id (e.g. metrics_middleware below).
    @app.middleware("http")
    async def tenant_context_middleware(request: Request, call_next):
        request.state.org_id = request.headers.get("X-Organization-Id")
        return await call_next(request)

    # ── Prometheus metrics collection ───────────────────────────────────────
    @app.middleware("http")
    async def metrics_middleware(request: Request, call_next):
        import time as _time
        t0       = _time.perf_counter()
        response = await call_next(request)
        duration = _time.perf_counter() - t0
        path = request.url.path
        # Label by the matched route template, not the raw path: anonymous
        # requests to arbitrary unique paths used to add a permanent metrics
        # key each, growing memory without bound.
        route = request.scope.get("route")
        label = getattr(route, "path", None) or "unmatched"
        try:
            from app.routers.metrics import record_http
            record_http(request.method, label, response.status_code, duration)
        except Exception:
            pass
        # Best-effort org-scoped API request metering — fire-and-forget so a
        # Redis/DB hiccup never adds latency or fails the actual request.
        # Falls back to a direct header read if tenant_context_middleware
        # hasn't run yet on this request (Starlette middleware order isn't
        # load-bearing here — both paths read the same header).
        org_id = getattr(request.state, "org_id", None) or request.headers.get("X-Organization-Id")
        if org_id and path.startswith("/api/") and response.status_code < 400:
            async def _meter():
                try:
                    from app.billing import get_usage_service
                    await get_usage_service().record(org_id, "api_requests", 1)
                except Exception:
                    pass
            asyncio.create_task(_meter())
        return response

    # ── Global rate limiting (before auth, protects public endpoints too) ──
    @app.middleware("http")
    async def global_rate_limit_middleware(request: Request, call_next):
        if request.url.path.startswith("/api/") and not check_rate_limit(f"global:{_real_ip(request)}", max_calls=300, window=60):
            return JSONResponse(
                status_code=429,
                content={"detail": "Too many requests — please slow down."},
                headers={"Retry-After": "60"},
            )
        return await call_next(request)

    # ── Auth middleware (pure ASGI — doesn't buffer SSE) ───────────────────
    @app.middleware("http")
    async def api_auth_middleware(request: Request, call_next):
        path = request.url.path
        if (path.startswith("/api/")
                and not any(path.startswith(p) for p in PUBLIC_PREFIXES)
                and not is_public_social_oauth_request(request.method, path)
                and not is_public_integration_request(request.method, path)
                and not study_library_router.is_public_study_request(request.method, path)
                and not study_library_router.is_study_publish_request(request)):
            sub_token, bearer = extract_auth_credentials(request)

            if (sub_token and verify_token(sub_token)) or (bearer and verify_token(bearer)):
                pass  # valid subscription token (X-Sub-Token/cookie, or Authorization: Bearer)
            elif has_api_key_header(request):
                # API-key request (Authorization: ApiKey flow_... or X-API-Key: flow_...).
                # SECURITY FIX: this branch used to `pass` without checking the
                # key at all, deferring to a require_api_key() dependency that
                # most routes never declare — so any junk value bypassed auth.
                # The key is now validated here; scope checks stay on the route.
                try:
                    request.state.api_key = await validate_api_key(extract_raw_api_key(request))
                except HTTPException as exc:
                    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
                except Exception:
                    logging.getLogger(__name__).exception("API key validation failed")
                    return JSONResponse(status_code=503, content={"detail": "Authentication temporarily unavailable"})
            else:
                # Fall back to JWT — registered users who logged in via the
                # new auth system are authorized even without a sub_token.
                from app.core.jwt_utils import decode_access_token
                import jwt as _pyjwt
                if not bearer:
                    return JSONResponse(status_code=401, content={"detail": "Subscription required"})
                try:
                    decode_access_token(bearer)
                except _pyjwt.ExpiredSignatureError:
                    # Distinct from "invalid/missing" so a client can tell
                    # "silently refresh and retry" apart from "force a full
                    # re-login" — previously every failure reason (expired,
                    # invalid signature, missing entirely) collapsed into
                    # the same generic message here, even though
                    # get_current_user (app/routers/auth_users.py) already
                    # made this exact distinction for the handful of routes
                    # it guards. Same shape as the existing QuotaExceeded/
                    # BulkheadFull handlers above (detail + machine-readable
                    # "error" key).
                    return JSONResponse(status_code=401, content={
                        "detail": "Token expired", "error": "token_expired",
                    })
                except Exception:
                    return JSONResponse(status_code=401, content={"detail": "Subscription required"})
        return await call_next(request)

    # ── CORS + security headers ─────────────────────────────────────────────
    _cors_origins = (
        [APP_URL] if APP_URL and APP_URL != "http://localhost:8000"
        else ["http://localhost:5173", "http://localhost:8000", "http://127.0.0.1:8000"]
    )
    # In a Vercel+Render split deployment FRONTEND_URL is the Vercel origin and
    # must be allowed so browser preflight requests don't get blocked by CORS.
    if FRONTEND_URL and FRONTEND_URL not in _cors_origins:
        _cors_origins = _cors_origins + [FRONTEND_URL]
    _cors_origins = _cors_origins + [o for o in EXTRA_CORS_ORIGINS if o not in _cors_origins]
    app.add_middleware(AccessLogMiddleware)
    app.add_middleware(RequestIdMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "X-Sub-Token", "X-Request-Id", "X-Organization-Id", "X-API-Key"],
    )
    # Outermost middleware: enforces upload body limit at the ASGI receive level
    # so chunked bodies without Content-Length are rejected before full buffering.
    app.add_middleware(UploadBodySizeLimitMiddleware)
    # Compress responses ≥1KB — runs outermost so it sees the full response.
    app.add_middleware(GZipMiddleware, minimum_size=1024)
    # Outermost of all: plain-HTTP requests never reach the app.
    app.add_middleware(HTTPSRedirectBehindProxyMiddleware)

    # ── API Routers (must be registered BEFORE the SPA catch-all) ───────────
    app.include_router(auth_users.router)
    app.include_router(orchestrator_router.router)
    app.include_router(runtime_api_router.router)
    app.include_router(commands_api_router.router)
    app.include_router(kernel_api_router.router)
    app.include_router(agent_os_api_router.router)
    app.include_router(planning_api_router.router)
    app.include_router(diagnostics_api_router.router)
    app.include_router(marketplace_router.router)
    app.include_router(marketplace_router.admin_router)
    app.include_router(arabic_api_router.router)
    app.include_router(workflow_api_router.router)
    app.include_router(jobs_api_router.router)
    app.include_router(api_keys_router_mod.router)
    app.include_router(ws_router.router)
    app.include_router(metrics_router.router)
    app.include_router(organizations_router.router)
    app.include_router(usage_api_router.router)
    app.include_router(org_billing_router.router)
    app.include_router(ai_router_api_router.router)
    app.include_router(events_api_router.router)
    app.include_router(plugins_router.router)
    app.include_router(sandbox_router.router)
    app.include_router(notifications_router.router)
    app.include_router(team_chat_router.router)
    app.include_router(integrations_router.router)
    from app.routers import integrations_oauth as integrations_oauth_router
    app.include_router(integrations_oauth_router.start_router)
    app.include_router(integrations_oauth_router.router)
    app.include_router(app_builder_router.router)
    app.include_router(ws_ticket_router.router)
    app.include_router(training_router.router)
    app.include_router(shorts_router)
    app.include_router(saved_shorts_router)
    app.include_router(cinema_router)
    app.include_router(library_router.router)
    app.include_router(study_library_router.router)
    app.include_router(study_workflows_router.router)
    # Business Lab — Plan & Validation Engine
    app.include_router(business_plans_router.router)
    # Automation — Phase 5 Gate 3
    app.include_router(automation_api_router.router)
    app.include_router(automation_api_router.runs_router)
    app.include_router(automation_webhooks_router.router)
    # Multi-Device Control
    app.include_router(devices_router.router)
    app.include_router(devices_router.sessions_router)
    app.include_router(ws_device_router.router)
    # Flow Next — Discover (Phase 1)
    app.include_router(discover_router.router)
    # Lead Engine
    app.include_router(careers_router.router)
    app.include_router(leads_router.router)
    app.include_router(pilot_requests_router.router)
    app.include_router(saas_factory_router.router)
    # Social Publisher — Phase 1
    app.include_router(social_publisher_router.router)
    app.include_router(attribution_router.router)
    for r in (health, subscriptions, chat, stats, projects, build,
              agents, tasks, social, youtube, package, design, runtime, inference):
        app.include_router(r.router)

    from app.routers import project_plans, project_runs
    app.include_router(project_plans.router)
    app.include_router(project_runs.router)

    # ── API-only mode: redirect browser navigation to the Vercel frontend ─────
    _frontend = FRONTEND_URL.rstrip("/") if FRONTEND_URL else None

    def _frontend_redirect(path: str, request: Request) -> RedirectResponse:
        """Send a browser to the same path on the frontend, query string kept.

        The host always comes from FRONTEND_URL: leading slashes or backslashes
        in the path are dropped so it can never become //other-host, and the
        result is checked to stay on the frontend's host.
        """
        from urllib.parse import urlsplit, urlunsplit

        front = urlsplit(_frontend)
        clean = path.lstrip("/\\")
        target = urlunsplit((
            front.scheme,
            front.netloc,
            front.path.rstrip("/") + ("/" + clean if clean else ""),
            request.url.query,
            "",
        ))
        if urlsplit(target).netloc != front.netloc:
            target = _frontend
        return RedirectResponse(url=target, status_code=302)

    @app.get("/", include_in_schema=False)
    async def root(request: Request):
        if _frontend:
            return _frontend_redirect("", request)
        return JSONResponse({"status": "ok", "service": "Flow API"})

    # ── SPA catch-all (MUST be last — only reached if no API route matched) ─
    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa_fallback(full_path: str, request: Request):
        if _frontend:
            # Keep the query string: links such as /reset-password?token=… and
            # Stripe's /?subscribed=1 return URL need it on the frontend.
            return _frontend_redirect(full_path, request)
        return JSONResponse({"status": "not_found", "path": full_path}, status_code=404)

    return app
