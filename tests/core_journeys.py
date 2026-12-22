"""End-to-end journeys on the real app and a real Postgres. Mocks returning
dicts and lists hid that asyncpg hands JSONB back as text.

Not collected directly: test_core_hardening.py runs this in its own process."""
import asyncio
import json
import time
import types
import uuid

import httpx
import pytest


async def _until(check, timeout=10.0):
    """Wait for an async condition instead of guessing a sleep."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = await check()
        if value:
            return value
        await asyncio.sleep(0.05)
    raise AssertionError("condition not met in time")


SPEC = {
    "name": "CRM", "description": "d",
    "entities": [{"name": "customers", "display_name": "Customers",
                  "columns": [{"name": "email", "type": "text"}]}],
    "pages": [{"name": "List", "entity": "customers", "kind": "list"}],
    "roles": [], "agents": [], "integrations": [],
    "workflows": [{"name": "welcome", "trigger": "when created",
                   "steps": [{"type": "notify", "action": "Say <hi>"},
                             {"type": "create", "action": "x"}]}],
}


@pytest.fixture
async def flow(monkeypatch):
    """A signed-in client with its own organization on the real app."""
    import app.factory as factory
    monkeypatch.setattr(factory, "check_rate_limit", lambda *a, **k: True)
    app = factory.create_app()
    async with factory.lifespan(app):
        from app.core.db import get_pool
        pool = get_pool()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://t", timeout=30) as c:
            email, pw = f"core-{uuid.uuid4().hex[:8]}@example.com", "Str0ng!Passw0rd"
            await c.post("/api/auth/register", json={"name": "Core", "email": email, "password": pw})
            await pool.execute("UPDATE users SET email_verified=true WHERE email=$1", email)
            tok = (await c.post("/api/auth/login", json={"email": email, "password": pw})).json()
            c.headers["Authorization"] = f"Bearer {tok['access_token']}"
            if tok.get("sub_token"):
                c.headers["X-Sub-Token"] = tok["sub_token"]
            org = (await c.post("/api/orgs", json={"name": "Core org"})).json()["id"]
            c.headers["X-Organization-Id"] = org
            uid = await pool.fetchval("SELECT id FROM users WHERE email=$1", email)
            yield types.SimpleNamespace(c=c, pool=pool, uid=uid, org=org)
            await pool.execute("UPDATE automation_definitions SET is_active=false WHERE organization_id::text=$1", org)


def _schedule(tid, **over):
    return {"id": tid, "kind": "schedule", "next_run_at": time.time() - 5,
            "schedule_interval_s": 3600, **over}


async def _create(flow, name, steps, **over):
    r = await flow.c.post("/api/automations", json={"name": name, "definition": {"steps": steps}, **over})
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _run_status(flow, run_id, *wanted):
    async def check():
        run = (await flow.c.get(f"/api/automation-runs/{run_id}")).json()
        return run if run["status"] in wanted else None
    return await _until(check)


async def _automation_journey(flow):
    from app.core.workflow.automation_scheduler import _handle_automation_run, _tick_schedule_triggers
    noop = [{"id": "s", "kind": "noop"}]

    # Every due schedule fires once, and both move to their next slot.
    did = await _create(flow, "Scheduled", noop, is_active=True, triggers=[_schedule("a"), _schedule("b")])
    await _tick_schedule_triggers()
    await _tick_schedule_triggers()
    assert await flow.pool.fetchval(
        "SELECT count(*) FROM automation_runs WHERE definition_id::text=$1", did) == 2
    stored = json.loads(await flow.pool.fetchval(
        "SELECT triggers FROM automation_definitions WHERE id::text=$1", did))
    assert all(t["next_run_at"] > time.time() + 3000 for t in stored)

    # A schedule that could never fire is refused on create and on update.
    for bad in ({"schedule_interval_s": 0}, {"schedule_interval_s": "x"}, {"next_run_at": None}, {"id": ""}):
        body = {"name": "Bad", "definition": {"steps": noop}, "triggers": [_schedule("a", **bad)]}
        r = await flow.c.post("/api/automations", json=body)
        assert r.status_code == 422 and "invalid_schedule" in r.text, r.text
        r = await flow.c.put(f"/api/automations/{did}", json={"triggers": body["triggers"]})
        assert r.status_code == 422, r.text

    # Rejecting a gate stops the run before the dependent step.
    gated = await _create(flow, "Gated", [
        {"id": "gate", "kind": "approval", "requires_approval": True},
        {"id": "danger", "kind": "noop", "depends_on": ["gate"]},
    ])
    run_id = (await flow.c.post(f"/api/automations/{gated}/run")).json()["run_id"]

    async def pending():
        return run_id in (await flow.c.get("/api/automation-runs/pending-approvals")).text
    await _until(pending)
    assert (await flow.c.post(f"/api/automation-runs/{run_id}/steps/gate/reject")).status_code == 200
    run = await _run_status(flow, run_id, "cancelled", "completed", "failed")
    assert run["status"] == "cancelled"
    assert {s["step_id"]: s["status"] for s in run["steps"]} == {"gate": "skipped", "danger": "skipped"}
    assert not await pending()
    for action in ("approve", "reject"):    # nothing left to decide
        r = await flow.c.post(f"/api/automation-runs/{run_id}/steps/gate/{action}")
        assert r.status_code == 409, r.text

    # A run cancelled while queued never executes, even if its job is delivered.
    queued = str(uuid.uuid4())
    await flow.pool.execute(
        "INSERT INTO automation_runs (run_id, definition_id, organization_id, name, status) "
        "SELECT $1, id, organization_id, name, 'cancelled' FROM automation_definitions WHERE id::text=$2",
        queued, did)
    await _handle_automation_run(types.SimpleNamespace(id="j", payload={
        "run_id": queued, "definition_id": did, "organization_id": flow.org, "org_id": flow.org}))
    assert await flow.pool.fetchval("SELECT status FROM automation_runs WHERE run_id=$1", queued) == "cancelled"


async def _app_builder_journey(flow, monkeypatch):
    from app.services.app_builder import get_app_builder_service
    reply = {"spec": SPEC}

    class Gateway:
        async def complete(self, *a, **k):
            return types.SimpleNamespace(content=json.dumps(reply["spec"]), tool_calls=[], usage=None)
    monkeypatch.setattr(get_app_builder_service(), "_gw", Gateway())

    r = await flow.c.post("/api/app-builder/apps",
                          json={"prompt": "build me a crm app please", "include_automation": True})
    assert r.status_code == 200, r.text
    url = f"/api/app-builder/apps/{r.json()['id']}"

    async def built():
        r = await flow.c.get(url)
        assert r.status_code == 200, r.text
        return r.json() if r.json()["build_status"] in ("ready", "partial", "failed") else None
    app = await _until(built)
    assert app["build_status"] == "partial"                 # the unsupported step is reported
    assert app["spec"]["entities"][0]["name"] == "customers"
    assert any("unsupported action types ['create']" in w for w in app["build_warnings"])

    # The generated workflow is a real automation, switched off, with an email step.
    saved = await flow.pool.fetch(
        "SELECT definition, is_active FROM automation_definitions "
        "WHERE organization_id::text=$1 AND name LIKE 'CRM%'", flow.org)
    assert [row["is_active"] for row in saved] == [False]
    step, = json.loads(saved[0]["definition"])["steps"]
    assert step["kind"] == "email" and step["args"]["body"] == "Say &lt;hi&gt;"

    # Modify creates the new table and the new column on the existing table.
    new = json.loads(json.dumps(SPEC))
    new["entities"][0]["columns"].append({"name": "phone", "type": "text"})
    new["entities"].append({"name": "deals", "columns": [{"name": "amount", "type": "numeric"}]})
    reply["spec"] = new
    r = await flow.c.post(f"{url}/modify", json={"prompt": "add deals and phone"})
    assert r.status_code == 200, r.text
    columns = {row["column_name"] for row in await flow.pool.fetch(
        "SELECT column_name FROM information_schema.columns WHERE table_name LIKE $1",
        f"ab\\_{app['id'].replace('-', '')[:12]}\\_%")}
    assert {"email", "phone", "amount"} <= columns

    r = await flow.c.post(f"{url}/retry")
    assert r.status_code == 200, r.text
    await _until(built)

    assert (await flow.c.delete(url)).status_code == 200
    assert app["id"] not in (await flow.c.get("/api/app-builder/apps")).text
    assert (await flow.c.get(url)).status_code == 404
    assert (await flow.c.delete(url)).status_code == 404


async def _usage_logs_journey(flow):
    await flow.pool.execute(
        "INSERT INTO usage_logs (user_id, action, details) VALUES ($1, 'x', '{\"a\": 1}')", flow.uid)
    r = await flow.c.get("/api/usage-logs")
    assert r.status_code == 200, r.text
    assert {"a": 1} in [e["details"] for e in r.json()]
    r = await flow.c.get("/api/stats")
    assert {"a": 1} in [e["details"] for e in r.json()["recent_activity"]]


async def test_journeys(flow, monkeypatch):
    """One test: the app may start only once per process."""
    await _automation_journey(flow)
    await _app_builder_journey(flow, monkeypatch)
    await _usage_logs_journey(flow)
