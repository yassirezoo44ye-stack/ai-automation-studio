"""PostgreSQL-owned SaaS run locks and crash recovery.

No automatic retry/provider invocation. An interrupted managed project becomes
FAILED and is resumed only by the user, from its durable checkpoint.
"""
from __future__ import annotations

import asyncio
import logging
import os
import uuid

import asyncpg

log = logging.getLogger(__name__)
_ACTIVE_PHASES = ["IDEA", "BLUEPRINT", "BUILDING", "TESTING", "VERIFYING", "DEPLOYING"]
_LOCK_KEY = "hashtextextended('flow:saas-factory:' || $1::text, 0)"
_APP_LOCK_KEY = "hashtextextended('flow:app-builder:' || $1::text, 0)"


def saas_lock_slots(pool: asyncpg.Pool) -> int:
    # SaaS waits for a separate build worker; partition the long-lived locks
    # so it cannot exhaust the pool and starve the very job it awaits.
    return min(max(0, int(os.getenv("BULKHEAD_SAAS_FACTORY_LIMIT", "4"))),
               max(0, (pool.get_max_size() - 1) // 2))


def app_lock_slots(pool: asyncpg.Pool) -> int:
    return max(0, pool.get_max_size() - 1 - saas_lock_slots(pool))


class ProjectRunLock:
    def __init__(self, context, connection, project_id: str, key_sql: str = _LOCK_KEY):
        self.context = context
        self.connection = connection
        self.project_id = project_id
        self.key_sql = key_sql
        self._listener = None
        self._released = False

    def watch(self, task: asyncio.Task) -> None:
        # A lost PostgreSQL session releases its lock. Cancel the owner so
        # it cannot continue to launch app work after losing ownership.
        if self.connection.is_closed():
            raise asyncio.CancelledError("SaaS run lock connection closed")
        self._listener = lambda _: task.cancel()
        self.connection.add_termination_listener(self._listener)

    async def release(self) -> None:
        if self._released:
            return
        self._released = True
        try:
            if not self.connection.is_closed():
                if self._listener:
                    self.connection.remove_termination_listener(self._listener)
                await self.connection.fetchval(
                    f"SELECT pg_advisory_unlock({self.key_sql})", self.project_id,
                )
        finally:
            await self.context.__aexit__(None, None, None)


async def claim_project_lock(pool: asyncpg.Pool, project_id: str) -> ProjectRunLock:
    return await _claim_lock(pool, project_id, _LOCK_KEY)


async def claim_app_build_lock(pool: asyncpg.Pool, app_id: str) -> ProjectRunLock:
    return await _claim_lock(pool, app_id, _APP_LOCK_KEY)


async def _claim_lock(pool: asyncpg.Pool, project_id: str, key_sql: str) -> ProjectRunLock:
    project_id = str(uuid.UUID(project_id))
    context = pool.acquire(timeout=10)
    conn = await context.__aenter__()
    try:
        if not await conn.fetchval(f"SELECT pg_try_advisory_lock({key_sql})", project_id):
            raise ValueError("This project already has an active pipeline.")
        return ProjectRunLock(context, conn, project_id, key_sql)
    except BaseException:
        await context.__aexit__(None, None, None)
        raise


async def try_project_transaction_lock(conn: asyncpg.Connection, project_id: str) -> bool:
    return bool(await conn.fetchval(
        f"SELECT pg_try_advisory_xact_lock({_LOCK_KEY})", str(uuid.UUID(project_id)),
    ))


async def recover_interrupted_runs(pool: asyncpg.Pool) -> int:
    # Legacy deployments did not acquire the lock; never guess whether
    # their rows are active during a rolling deployment.
    async with pool.acquire(timeout=10) as conn:
        rows = await conn.fetch(
            "SELECT id, org_id FROM saas_factory_projects "
            "WHERE run_lock_managed AND phase=ANY($1::text[]) ORDER BY updated_at LIMIT 500",
            _ACTIVE_PHASES,
        )
    recovered = 0
    for row in rows:
        async with pool.acquire(timeout=10) as conn, conn.transaction():
            if not await try_project_transaction_lock(conn, str(row["id"])):
                continue
            updated = await conn.execute(
                "UPDATE saas_factory_projects SET phase='FAILED', "
                "error_message='Server interrupted the pipeline. Resume to continue from the saved checkpoint.', "
                "updated_at=now(), completed_at=NULL, run_lock_managed=FALSE "
                "WHERE id=$1 AND org_id=$2 AND run_lock_managed AND phase=ANY($3::text[])",
                row["id"], row["org_id"], _ACTIVE_PHASES,
            )
            recovered += updated == "UPDATE 1"
    return recovered


async def recover_interrupted_app_builds(pool: asyncpg.Pool) -> int:
    async with pool.acquire(timeout=10) as conn:
        rows = await conn.fetch(
            "SELECT id, organization_id, retry_count FROM app_builder_apps "
            "WHERE worker_lock_managed AND build_status='building' ORDER BY updated_at LIMIT 500"
        )
    recovered = 0
    for row in rows:
        async with pool.acquire(timeout=10) as conn, conn.transaction():
            if not await conn.fetchval(
                f"SELECT pg_try_advisory_xact_lock({_APP_LOCK_KEY})", str(row["id"]),
            ):
                continue
            updated = await conn.execute(
                "UPDATE app_builder_apps SET build_status='failed', worker_lock_managed=FALSE, "
                "error='Build interrupted. Retry to continue.', completed_at=now(), updated_at=now() "
                "WHERE id=$1 AND organization_id=$2 AND retry_count=$3 "
                "AND worker_lock_managed AND build_status='building'",
                row["id"], row["organization_id"], row["retry_count"],
            )
            recovered += updated == "UPDATE 1"
    return recovered


async def recovery_loop(pool: asyncpg.Pool) -> None:
    while True:
        try:
            count = await recover_interrupted_runs(pool)
            if count:
                log.info("Recovered %s interrupted SaaS projects for manual resume", count)
        except Exception:
            log.exception("SaaS recovery check failed")
        try:
            count = await recover_interrupted_app_builds(pool)
            if count:
                log.info("Recovered %s interrupted app builds for manual retry", count)
        except Exception:
            log.exception("App build recovery check failed")
        await asyncio.sleep(60)
