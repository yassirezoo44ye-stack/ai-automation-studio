import json
import os
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from types import SimpleNamespace

import asyncpg
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
import pytest

from app.routers import workspace_assistant as wa
from app.core.auth import make_token
from app.tenancy.context import get_current_user


def test_exact_approval_required():
    body = {"project_id": uuid.uuid4(), "request_id": uuid.uuid4(), "title": "Follow up"}
    for value in (None, False, "true", 1):
        with pytest.raises(ValueError):
            wa.ApprovedTask(**body, approved=value)
    assert wa.ApprovedTask(**body, approved=True).approved


def test_invalid_or_hallucinated_citations_rejected():
    assert wa._validated_reply('{"text":"Thursday","citations":[2,2,1]}', "search", 2)["citations"] == [2, 1]
    for wrong in ('{"text":"x","citations":[]}', '{"text":"x","citations":[3]}', '{"text":"x","citations":[true]}'):
        with pytest.raises(ValueError):
            wa._validated_reply(wrong, "search", 2)
    assert wa._validated_reply('{"text":"","citations":[]}', "search", 0)["text"] == ""


def test_file_search_uses_literal_evidence_and_late_matches():
    terms = wa._terms("متى موعد تسليم الفاتورة؟")
    f = wa.TextFile(name="خطة.txt", text="A " * 2500 + "موعد تسليم الفاتورة الخميس")
    sources = list(wa._file_sources([f], terms))
    assert sources[0]["label"] == "خطة.txt"
    assert "الفاتورة الخميس" in sources[0]["excerpt"]
    assert list(wa._file_sources([f], ["nonexistent"])) == []


def test_contiguous_summary_is_marked_partial():
    c = uuid.uuid4()
    newest = [
        {"id": uuid.uuid4(), "conversation_id": c, "title": "Ops", "role": "user",
         "created_at": datetime.now(timezone.utc), "content": str(i) * 4000}
        for i in range(6)
    ]
    sources, partial = wa._coverage(newest)
    assert partial and [src["excerpt"][0] for src in sources] == ["4", "3", "2", "1", "0"]


@pytest.mark.asyncio
async def test_real_postgres_flow_without_live_provider(monkeypatch):
    dsn = os.getenv("FLOW_ASSIST_TEST_DSN")
    if not dsn:
        pytest.skip("Use an isolated local PostgreSQL and FLOW_ASSIST_TEST_DSN.")
    from urllib.parse import urlsplit
    assert urlsplit(dsn).hostname in {None, "localhost", "127.0.0.1", "::1"}
    conn = await asyncpg.connect(dsn)
    schema = f"assistant_test_{uuid.uuid4().hex}"
    await conn.execute(f"CREATE SCHEMA {schema}")
    try:
        pool = await asyncpg.create_pool(dsn, min_size=1, max_size=3, server_settings={"search_path": schema})
        async with pool.acquire() as db:
            await db.execute("""
                CREATE TABLE users(id uuid PRIMARY KEY, email text NOT NULL);
                CREATE TABLE projects(id uuid PRIMARY KEY, user_id uuid NOT NULL, name text, created_at timestamptz DEFAULT NOW());
                CREATE TABLE conversations(id uuid PRIMARY KEY, project_id uuid NOT NULL, title text NOT NULL);
                CREATE TABLE messages(id uuid PRIMARY KEY, conversation_id uuid NOT NULL, role text, content text, created_at timestamptz DEFAULT NOW());
                CREATE TABLE chat_messages(id uuid PRIMARY KEY, organization_id uuid NOT NULL, team_id uuid,
                    body text NOT NULL, created_at timestamptz DEFAULT NOW(), deleted_at timestamptz);
                CREATE TABLE tasks(id uuid PRIMARY KEY, owner_email text NOT NULL, project_id uuid, conversation_id uuid,
                    title text NOT NULL, notes text, status text DEFAULT 'pending', source text);
            """)
            uid, other, pid, foreign, conv, foreign_conv, org, foreign_org, team = [uuid.uuid4() for _ in range(9)]
            await db.executemany("INSERT INTO users VALUES ($1,$2)", [(uid,"a@example.test"), (other,"b@example.test")])
            await db.executemany("INSERT INTO projects(id,user_id,name) VALUES ($1,$2,$3)", [(pid,uid,"Demo Project"), (foreign,other,"Another")])
            await db.executemany("INSERT INTO conversations VALUES ($1,$2,$3)", [(conv,pid,"Billing"), (foreign_conv,foreign,"Private")])
            await db.executemany("INSERT INTO messages VALUES ($1,$2,'user',$3,NOW()+$4*interval '1 hour')", [
                (uuid.uuid4(),conv,"Invoice is due Thursday", -1),
                (uuid.uuid4(),conv,"Historical waiting item", -200),
                (uuid.uuid4(),foreign_conv,"Invoice unavailable-private-other-project", -1),
            ])
            await db.executemany("INSERT INTO chat_messages VALUES($1,$2,$3,$4,NOW(),$5)", [
                (uuid.uuid4(),org,None,"Invoice public-room evidence",None),
                (uuid.uuid4(),org,team,"Invoice team-room evidence",None),
                (uuid.uuid4(),foreign_org,None,"Invoice another org",None),
                (uuid.uuid4(),org,None,"Invoice deleted evidence",datetime.now(timezone.utc)),
            ])
        async def noop(*a, **k):
            pass

        class Teams:
            async def get_member_role(self, oid, user):
                return "member" if oid == str(org) and user == str(uid) else None

            async def has_permission(self, oid, user, **kwargs):
                return await self.get_member_role(oid, user) is not None and kwargs == {"resource": "chat", "action": "read"}

            async def get_team(self, oid, tid):
                return {"id": tid} if oid == str(org) and tid == str(team) else None

        @asynccontextmanager
        async def acquire():
            yield

        async def quota(request):
            return request.headers.get("x-organization-id")

        calls = []
        class Model:
            def __init__(self, **_):
                pass

            async def complete(self, req, **kwargs):
                assert kwargs["auto_tools"] is False and req.tools is None and req.memory_enabled is False
                data = json.loads(req.messages[0].content)
                calls.append(data)
                if data["brief"] == "task":
                    response = {"title":"Follow up on invoice","notes":"Ask for receipt."}
                elif data["brief"] == "draft":
                    response = {"text":"Please send the invoice.","citations":[]}
                else:
                    response = {"text":"Grounded result","citations": [n["number"] for n in data["evidence"]]}
                return SimpleNamespace(content=json.dumps(response), usage=SimpleNamespace(total_tokens=5))

        def test_identity():
            return {"id": str(uid), "email": "a@example.test"}

        monkeypatch.setattr(wa, "get_pool", lambda: pool)
        monkeypatch.setattr(wa, "ensure_tasks_table", noop)
        monkeypatch.setattr(wa, "ai_rate_limit", lambda _: None)
        monkeypatch.setattr(wa, "check_org_quota", quota)
        monkeypatch.setattr(wa, "record_org_tokens", noop)
        monkeypatch.setattr(wa, "get_bulkhead", lambda *_: SimpleNamespace(acquire=acquire))
        monkeypatch.setattr(wa, "InferenceEngine", Model)
        monkeypatch.setattr("app.tenancy.context.get_tenancy_service", Teams)
        monkeypatch.setattr(wa, "get_tenancy_service", Teams)
        app = FastAPI()
        app.dependency_overrides[get_current_user] = test_identity
        app.include_router(wa.router)
        app.include_router(wa.channel_router)
        headers = {"X-Sub-Token": make_token("a@example.test", False, 0)}
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test", headers=headers) as client:
            project_path = "/api/workspace-assistant/assist"
            room_path = f"/api/orgs/{org}/chat/assistant"
            task_path = "/api/workspace-assistant/tasks"
            r = await client.post(project_path, json={"project_id":"demo","mode":"search","text":"Invoice",
                                                      "files":[{"name":"quote.txt","text":"Invoice copy"}]})
            assert r.status_code == 200, r.text
            assert r.json()["status"] == "ok" and [s["kind"] for s in r.json()["sources"]] == ["message","file"]
            assert "Thursday" in r.json()["sources"][0]["excerpt"]
            assert "private" not in json.dumps(calls)
            calls_at = len(calls)
            assert (await client.post(project_path, json={"project_id":str(foreign),"mode":"search","text":"Invoice"})).status_code == 404
            assert (await client.post(project_path, json={"project_id":str(pid),"conversation_id":str(foreign_conv),"mode":"summary"})).status_code == 404
            empty = await client.post(project_path, json={"project_id":str(pid),"mode":"search","text":"nonexistent"})
            assert empty.json()["status"] == "empty" and len(calls) == calls_at
            r = await client.post(project_path,json={"project_id":str(pid),"mode":"summary","conversation_id":str(conv)})
            assert r.json()["meta"]["items"] == 2
            r = await client.post(project_path,json={"project_id":str(pid),"mode":"catchup","hours":24})
            assert r.json()["meta"]["items"] == 1
            room_headers = {"X-Organization-Id": str(org)}
            r = await client.post(room_path, json={"mode":"search","text":"invoice"}, headers=room_headers)
            assert r.json()["sources"][0]["excerpt"] == "Invoice public-room evidence"
            r = await client.post(f"/api/orgs/{org}/teams/{team}/chat/assistant", json={"mode":"summary"}, headers=room_headers)
            assert [s["excerpt"] for s in r.json()["sources"]] == ["Invoice team-room evidence"]
            assert (await client.post(f"/api/orgs/{foreign_org}/chat/assistant", json={"mode":"summary"}, headers=room_headers)).status_code == 404
            assert (await client.post(f"/api/orgs/{org}/teams/{uuid.uuid4()}/chat/assistant", json={"mode":"summary"}, headers=room_headers)).status_code == 404
            assert (await client.post(room_path, json={"mode":"draft","text":"draft"}, headers=room_headers)).json()["text"] == "Please send the invoice."
            r = await client.post(project_path,json={"project_id":str(pid),"mode":"task","text":"task","conversation_id":str(conv)})
            assert r.json()["task"]["title"] == "Follow up on invoice"
            async with pool.acquire() as db:
                assert await db.fetchval("SELECT count(*) FROM tasks") == 0
                assert await db.fetchval("SELECT count(*) FROM chat_messages") == 4
            body = {**r.json()["task"], "project_id":str(pid),"conversation_id":str(conv),"request_id":str(uuid.uuid4()),"approved":True}
            assert (await client.post(task_path,json={**body,"approved":False})).status_code == 422
            first = await client.post(task_path,json=body)
            assert first.status_code == 200 and first.json()["task"]["status"] == "pending"
            assert (await client.post(task_path,json=body)).json() == first.json()
            assert (await client.post(task_path,json={**body,"notes":"another value"})).status_code == 409
        async with pool.acquire() as db:
            assert await db.fetchval("SELECT count(*) FROM tasks") == 1
            assert str(await db.fetchval("SELECT id FROM tasks")) == first.json()["task"]["id"]
        await pool.close()
    finally:
        try:
            await conn.execute(f"DROP SCHEMA {schema} CASCADE")
        finally:
            await conn.close()
