"""The backup script copies every row of tenant tables, or refuses (real Postgres)."""
import os
import re
import shutil
import subprocess
import uuid
from urllib.parse import urlsplit, urlunsplit

import asyncpg
import pytest

from app.tenancy.rls import enable_backup_read

_URL = os.getenv("STUDY_TEST_DATABASE_URL")
_SCRIPT = os.path.join(os.path.dirname(__file__), "..", "scripts", "backup", "db_backup.sh")


def _client_can_dump() -> bool:
    return all(shutil.which(tool) for tool in ("pg_dump", "pg_restore", "psql"))


def _with(url: str, database: str, role: str | None = None) -> str:
    parts = urlsplit(url)
    host = parts.netloc.split("@")[-1]
    return urlunsplit((parts.scheme, f"{role}:pw@{host}" if role else parts.netloc, f"/{database}", "", ""))


@pytest.mark.skipif(not (_URL and _client_can_dump()), reason="needs Postgres and its client tools")
@pytest.mark.parametrize("policy_added", [True, False])
async def test_backup_is_complete_or_refused(tmp_path, policy_added):
    tag = uuid.uuid4().hex[:10]
    role, source, scratch = f"bk_{tag}", f"bk_src_{tag}", f"bk_dst_{tag}"
    admin = await asyncpg.connect(_URL)
    server, client = admin.get_server_version().major, subprocess.check_output(["pg_dump", "--version"], text=True)
    major = int(client.split()[2].split(".")[0])
    if major < server:
        await admin.close()
        pytest.skip("pg_dump is older than the server")
    try:
        # An ordinary owner, like production: superusers skip row security.
        await admin.execute(f"CREATE ROLE {role} LOGIN PASSWORD 'pw'")
        for name in (source, scratch):
            await admin.execute(f"CREATE DATABASE {name} OWNER {role}")
        conn = await asyncpg.connect(_with(_URL, source, role))
        try:
            await conn.execute("CREATE TABLE users (id int); CREATE TABLE projects (id int);"
                               "CREATE TABLE organizations (id uuid PRIMARY KEY)")
            await conn.executemany("INSERT INTO organizations VALUES ($1)", [(uuid.uuid4(),) for _ in range(3)])
            # A strict tenant policy, as in Business Lab: no organization set, no rows.
            await conn.execute("""
                ALTER TABLE organizations ENABLE ROW LEVEL SECURITY;
                ALTER TABLE organizations FORCE ROW LEVEL SECURITY;
                CREATE POLICY strict ON organizations USING (id::text = current_setting('app.current_org_id', true))
            """)
            if policy_added:
                await enable_backup_read(conn)
            # The application itself never sees more because of the backup policy.
            assert await conn.fetchval("SELECT count(*) FROM organizations") == 0
        finally:
            await conn.close()
        # A newer pg_restore can't load into an older server, so the restore half
        # runs only when the versions match (as they do in the backup workflow).
        restore = [_with(_URL, scratch, role)] if major == server else []
        run = subprocess.run(["bash", _SCRIPT, _with(_URL, source, role), str(tmp_path), *restore],
                             capture_output=True, text=True, timeout=120)
        if policy_added:
            assert run.returncode == 0, run.stderr
            dump = next(tmp_path.glob("*.dump"))
            data = subprocess.check_output(["pg_restore", "--data-only", "--table=organizations", "-f", "-", str(dump)],
                                           text=True)
            assert len(re.findall(r"^[0-9a-f-]{36}$", data, re.M)) == 3
            if restore:
                assert "organizations|3|" in next(tmp_path.glob("*.fingerprint.txt")).read_text()
        else:
            assert run.returncode != 0 and "refusing" in run.stderr and "organizations" in run.stderr
            assert not list(tmp_path.glob("*.dump"))
    finally:
        for name in (source, scratch):
            await admin.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
        await admin.execute(f"DROP ROLE IF EXISTS {role}")
        await admin.close()
