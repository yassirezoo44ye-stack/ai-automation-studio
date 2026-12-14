import asyncio
import os
import uuid
from urllib.parse import urlsplit

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.tenancy import context
from app.training import saved_shorts as lib


@pytest.mark.asyncio
async def test_durable_private_shorts(monkeypatch):
    dsn = os.getenv("FLOW_SHORTS_TEST_DSN")
    if not dsn:
        pytest.skip("Set FLOW_SHORTS_TEST_DSN to a temporary local PostgreSQL.")
    assert urlsplit(dsn).hostname in {"127.0.0.1", "localhost", "::1"}
    control = await asyncpg.connect(dsn)
    schema = f"short_test_{uuid.uuid4().hex}"
    await control.execute(f"CREATE SCHEMA {schema}")
    try:
        org, second_org, owner, other = [uuid.uuid4() for _ in range(4)]
        def pool_for_schema():
            return asyncpg.create_pool(dsn, min_size=1, max_size=4, server_settings={"search_path": schema})

        class Teams:
            async def get_member_role(self, org_id, user_id):
                return "member" if org_id in {str(org), str(second_org)} and user_id in {str(owner), str(other)} else None

        monkeypatch.setattr(context, "get_tenancy_service", Teams)
        monkeypatch.setattr(lib, "require_rate_limit", lambda *_, **__: None)

        def create_app(pool):
            a = FastAPI()
            a.include_router(lib.router)
            async def user(request: lib.Request):
                return {"id": request.headers.get("X-Fixture-User", str(owner)), "email": "qa@example.test"}

            a.dependency_overrides[context.get_current_user] = user
            monkeypatch.setattr(lib, "get_pool", lambda: pool)
            return a

        # Header + simple bytes are enough for the container gate. Browser QA
        # separately uses a real MP4 and tests playback.
        base = b"\x00\x00\x00\x10ftypmp42\x00\x00\x00\x00"
        endpoint = "/api/training/shorts/saved"
        auth = {"X-Organization-Id": str(org), "Content-Type": "video/mp4"}
        async with pool_for_schema() as pool:
            async with pool.acquire() as db:
                await db.execute("CREATE TABLE users (id uuid PRIMARY KEY); CREATE TABLE organizations (id uuid PRIMARY KEY)")
                await db.executemany("INSERT INTO users VALUES ($1)", [(owner,), (other,)])
                await db.executemany("INSERT INTO organizations VALUES ($1)", [(org,), (second_org,)])
                await db.execute(lib.SQL)
                await db.execute(lib.SQL)
            async with AsyncClient(transport=ASGITransport(app=create_app(pool)), base_url="http://test", headers=auth) as c:
                replies = await asyncio.gather(*[c.post(endpoint, content=base, params={"name": "عرض.mp4"}) for _ in range(3)])
                assert all(r.status_code == 200 for r in replies)
                video_id = replies[0].json()["id"]
                assert all(r.json()["id"] == video_id for r in replies)
                assert (await c.post(endpoint, content=b"not mp4")).status_code == 422
                assert (await c.post(endpoint, content=base + b"x" * lib.MAX_SHORT_BYTES)).status_code == 413
                for i in range(4):
                    assert (await c.post(endpoint, content=base + bytes([i]))).status_code == 200
                assert (await c.post(endpoint, content=base + b"f")).status_code == 409
                assert (await c.post(endpoint, content=base)).json()["id"] == video_id
        async with pool_for_schema() as pool:
            async with AsyncClient(transport=ASGITransport(app=create_app(pool)), base_url="http://test", headers=auth) as c:
                listing = await c.get(endpoint)
                assert listing.headers["cache-control"] == "private, no-store"
                assert len(listing.json()) == 5
                owner_file = await c.get(f"{endpoint}/{video_id}")
                assert owner_file.content == base and owner_file.headers["content-type"] == "video/mp4"
                for h in ({"X-Fixture-User": str(other)}, {"X-Organization-Id": str(second_org)}):
                    assert (await c.get(endpoint, headers=h)).json() == []
                    assert (await c.get(f"{endpoint}/{video_id}", headers=h)).status_code == 404
                    assert (await c.delete(f"{endpoint}/{video_id}", headers=h)).status_code == 404
                assert (await c.delete(f"{endpoint}/{video_id}")).status_code == 204
                assert len((await c.get(endpoint)).json()) == 4
    finally:
        await control.execute(f"DROP SCHEMA {schema} CASCADE")
        await control.close()
