"""Real PostgreSQL + ASGI journeys. Always use a disposable schema, never production."""

import asyncio
import os
import uuid

import asyncpg
import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI

from app.routers import workforce as routes
from app.core.rate_limit import rl_store
from app.tenancy.context import OrgContext
from app.workforce.schema import init_workforce_schema

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not os.getenv("WORKFORCE_TEST_DATABASE_URL"),
        reason="Isolated WORKFORCE_TEST_DATABASE_URL not configured",
    ),
]
SOURCE = "Check the product name before delivery.\n\nReport inventory differences to the supervisor."
DATA = {
    "source": SOURCE,
    "questions": [
        {
            "prompt": "What should you check?",
            "options": ["Product name", "Nothing"],
            "correct": 0,
            "evidence": "Check the product name before delivery.",
        }
    ],
}


@pytest_asyncio.fixture
async def db(monkeypatch):
    rl_store.clear()
    url = os.environ["WORKFORCE_TEST_DATABASE_URL"]
    schema = "workforce_test_" + uuid.uuid4().hex
    setup = await asyncpg.connect(url)
    await setup.execute(f'CREATE SCHEMA "{schema}"')
    pool = await asyncpg.create_pool(
        url, min_size=1, max_size=5, server_settings={"search_path": schema}
    )
    try:
        async with pool.acquire() as conn:
            await init_workforce_schema(conn)
            await init_workforce_schema(conn)
        monkeypatch.setattr(routes, "get_pool", lambda: pool)
        yield pool
    finally:
        await pool.close()
        await setup.execute(f'DROP SCHEMA "{schema}" CASCADE')
        await setup.close()


def client_app():
    scope = {
        "ctx": OrgContext(
            str(uuid.uuid4()), str(uuid.uuid4()), "test@example.test", "member"
        )
    }
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.org_context] = lambda: scope["ctx"]
    return app, scope


async def test_three_products_save_restore_grade_and_export(db):
    app, _ = client_app()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://test"
    ) as client:
        body = {
            "request_id": str(uuid.uuid4()),
            "title": "Store onboarding",
            "data": DATA,
        }
        response = await client.post("/api/workforce/ready", json=body)
        assert response.status_code == 200, response.text
        run = response.json()
        attempt = {"request_id": str(uuid.uuid4()), "answers": [0]}
        graded = await client.post(
            f"/api/workforce/runs/{run['id']}/attempts", json=attempt
        )
        assert graded.status_code == 200 and graded.json()["result"]["score"] == 100
        restored = (await client.get(f"/api/workforce/runs/{run['id']}")).json()
        assert restored["last_attempt"]["score"] == 100
        exported_training = await client.get(
            f"/api/workforce/runs/{run['id']}/export?format=json"
        )
        assert exported_training.json()["last_attempt"]["score"] == 100
        assert restored["fingerprint"] == run["fingerprint"]
        candidates = "candidate_id,name,skills,location,available_from,available_to,eligibility\na,=SUM(1),sales,Riyadh,2026-12-02T09:00:00Z,2026-12-02T17:00:00Z,confirmed\n"
        matched = await client.post(
            "/api/workforce/match",
            json={
                "request_id": str(uuid.uuid4()),
                "title": "Sales shift",
                "data": {
                    "skills": ["sales"],
                    "location": "Riyadh",
                    "starts_at": "2026-12-02T09:00:00Z",
                    "ends_at": "2026-12-02T17:00:00Z",
                    "candidates_csv": candidates,
                },
            },
        )
        assert matched.status_code == 200, matched.text
        assert (
            matched.json()["output"]["candidates"][0]["status"]
            == "matches_supplied_requirements"
        )
        exported = await client.get(
            f"/api/workforce/runs/{matched.json()['id']}/export?format=csv"
        )
        assert exported.status_code == 200 and "'=SUM(1)" in exported.text
        assert exported.headers["cache-control"] == "private, no-store"
        shifts = "shift_id,worker_id,planned_start,planned_end,actual_start,actual_end,hourly_rate\ns1,w1,2026-12-02T09:00:00Z,2026-12-02T17:00:00Z,2026-12-02T09:00:00Z,2026-12-02T15:00:00Z,12.35\n"
        audited = await client.post(
            "/api/workforce/audit",
            json={
                "request_id": str(uuid.uuid4()),
                "title": "Hours",
                "data": {"currency": "SAR", "shifts_csv": shifts},
            },
        )
        assert (
            audited.status_code == 200
            and audited.json()["output"]["shifts"][0]["amount"] == "74.10"
        )
        saved = (await client.get("/api/workforce/runs")).json()["items"]
        assert len(saved) == 3
        assert (await client.get("/api/workforce/runs")).headers[
            "cache-control"
        ] == "private, no-store"
        assert (await client.get(f"/api/workforce/runs/{run['id']}")).headers[
            "cache-control"
        ] == "private, no-store"
        assert all("input" not in item for item in saved)


async def test_concurrent_replay_and_attempt_replay_do_not_duplicate(db):
    app, _ = client_app()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://test"
    ) as client:
        body = {
            "request_id": str(uuid.uuid4()),
            "title": "Store onboarding",
            "data": DATA,
        }
        results = await asyncio.gather(
            *(client.post("/api/workforce/ready", json=body) for _ in range(4))
        )
        assert all(result.status_code == 200 for result in results)
        ids = {result.json()["id"] for result in results}
        assert len(ids) == 1
        run_id = ids.pop()
        conflict = await client.post(
            "/api/workforce/ready", json=body | {"title": "Different"}
        )
        assert conflict.status_code == 409
        attempt = {"request_id": str(uuid.uuid4()), "answers": [0]}
        responses = await asyncio.gather(
            *(
                client.post(f"/api/workforce/runs/{run_id}/attempts", json=attempt)
                for _ in range(3)
            )
        )
        assert all(r.status_code == 200 for r in responses)
        assert (
            await client.post(
                f"/api/workforce/runs/{run_id}/attempts",
                json=attempt | {"answers": [1]},
            )
        ).status_code == 409
    async with db.acquire() as conn:
        assert await conn.fetchval("SELECT count(*) FROM workforce_runs") == 1
        assert await conn.fetchval("SELECT count(*) FROM workforce_attempts") == 1


async def test_other_users_and_organizations_cannot_read_export_or_grade(db):
    app, scope = client_app()
    owner = scope["ctx"]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/workforce/ready",
            json={"request_id": str(uuid.uuid4()), "title": "Private", "data": DATA},
        )
        run_id = response.json()["id"]
        for ctx in [
            OrgContext(owner.org_id, str(uuid.uuid4()), "other@example.test", "owner"),
            OrgContext(str(uuid.uuid4()), owner.user_id, owner.user_email, "owner"),
        ]:
            scope["ctx"] = ctx
            assert (await client.get("/api/workforce/runs")).json()["items"] == []
            assert (
                await client.get(f"/api/workforce/runs/{run_id}")
            ).status_code == 404
            assert (
                await client.get(f"/api/workforce/runs/{run_id}/export")
            ).status_code == 404
            assert (
                await client.post(
                    f"/api/workforce/runs/{run_id}/attempts",
                    json={"request_id": str(uuid.uuid4()), "answers": [0]},
                )
            ).status_code == 404
    async with db.acquire() as conn:
        assert await conn.fetchval("SELECT count(*) FROM workforce_attempts") == 0


async def test_delete_removes_only_owned_report_and_cascades_attempts(db):
    app, _ = client_app()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://test"
    ) as client:
        run = (
            await client.post(
                "/api/workforce/ready",
                json={
                    "request_id": str(uuid.uuid4()),
                    "title": "Private",
                    "data": DATA,
                },
            )
        ).json()
        other = (
            await client.post(
                "/api/workforce/ready",
                json={"request_id": str(uuid.uuid4()), "title": "Keep", "data": DATA},
            )
        ).json()
        run_id = run["id"]
        assert (
            await client.post(
                f"/api/workforce/runs/{run_id}/attempts",
                json={"request_id": str(uuid.uuid4()), "answers": [0]},
            )
        ).status_code == 200
        assert (await client.delete(f"/api/workforce/runs/{run_id}")).status_code == 200
        assert (await client.delete(f"/api/workforce/runs/{run_id}")).status_code == 404
        assert (
            await client.get(f"/api/workforce/runs/{run_id}/export")
        ).status_code == 404
        assert (
            await client.post(
                f"/api/workforce/runs/{run_id}/attempts",
                json={"request_id": str(uuid.uuid4()), "answers": [0]},
            )
        ).status_code == 404
        assert (
            await client.get(f"/api/workforce/runs/{other['id']}")
        ).status_code == 200
    async with db.acquire() as conn:
        assert await conn.fetchval("SELECT count(*) FROM workforce_attempts") == 0
        assert await conn.fetchval("SELECT count(*) FROM workforce_runs") == 1


async def test_delete_waits_for_inflight_evaluation_then_cascades(db, monkeypatch):
    app, _ = client_app()
    entered, release = asyncio.Event(), asyncio.Event()
    original = routes.owned

    async def hold_pack(conn, ctx, run_id, **kwargs):
        row = await original(conn, ctx, run_id, **kwargs)
        if kwargs.get("lock"):
            entered.set()
            await release.wait()
        return row

    monkeypatch.setattr(routes, "owned", hold_pack)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://test"
    ) as client:
        run = (
            await client.post(
                "/api/workforce/ready",
                json={
                    "request_id": str(uuid.uuid4()),
                    "title": "Private",
                    "data": DATA,
                },
            )
        ).json()
        run_id = run["id"]
        evaluation = asyncio.create_task(
            client.post(
                f"/api/workforce/runs/{run_id}/attempts",
                json={"request_id": str(uuid.uuid4()), "answers": [0]},
            )
        )
        await asyncio.wait_for(entered.wait(), 3)
        deletion = asyncio.create_task(client.delete(f"/api/workforce/runs/{run_id}"))
        try:
            await asyncio.sleep(0.05)
            assert not deletion.done()
        finally:
            release.set()
        evaluated, deleted = await asyncio.wait_for(
            asyncio.gather(evaluation, deletion), 3
        )
        assert evaluated.status_code == 200 and deleted.status_code == 200
    async with db.acquire() as conn:
        assert await conn.fetchval("SELECT count(*) FROM workforce_runs") == 0
        assert await conn.fetchval("SELECT count(*) FROM workforce_attempts") == 0
