"""Generated app tables really hide other organizations' rows (real Postgres)."""
import os
import uuid

import asyncpg
import pytest

from app.tenancy.rls import app_tables_rls, enable_scoped_rls, protect_app_table

_URL = os.getenv("STUDY_TEST_DATABASE_URL")


@pytest.mark.skipif(not _URL, reason="needs STUDY_TEST_DATABASE_URL")
async def test_existing_app_tables_are_protected_and_isolated():
    app_id, org_a, org_b = str(uuid.uuid4()), uuid.uuid4(), uuid.uuid4()
    table = f"ab_{app_id.replace('-', '')[:12]}_task"
    role = f"rls_{uuid.uuid4().hex[:10]}"
    conn = await asyncpg.connect(_URL)
    tx = conn.transaction()
    await tx.start()
    try:
        await conn.execute(f"CREATE TABLE public.{table} (organization_id UUID NOT NULL)")
        await conn.executemany(f"INSERT INTO public.{table} VALUES ($1)", [(org_a,), (org_b,)])
        assert await app_tables_rls(conn, app_id) == {table: False}

        await enable_scoped_rls(conn)  # what every boot runs
        assert await app_tables_rls(conn, app_id) == {table: True}

        # Superusers bypass RLS, so look through an ordinary role that owns the table.
        await conn.execute(f"CREATE ROLE {role}; ALTER TABLE public.{table} OWNER TO {role}; "
                           f"GRANT USAGE ON SCHEMA public TO {role}; SET LOCAL ROLE {role}")
        assert await conn.fetchval(f"SELECT count(*) FROM public.{table}") == 2
        await conn.execute("SELECT set_config('app.current_org_id', $1, true)", str(org_a))
        assert await conn.fetch(f"SELECT organization_id FROM public.{table}") == [(org_a,)]
    finally:
        await tx.rollback()
        await conn.close()


@pytest.mark.parametrize("name", ["users", "ab_zz_task", "ab_000000000000_a; DROP TABLE users"])
async def test_only_generated_app_tables_are_accepted(name):
    with pytest.raises(ValueError):
        await protect_app_table(None, name)
