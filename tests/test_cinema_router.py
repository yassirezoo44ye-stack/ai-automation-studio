"""Flow Video API: ownership, editing, approval gating and the render queue."""
import asyncio
import io
import uuid

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from PIL import Image

from app.cinema import queue as cq
from app.cinema import router as cr
from app.cinema.store import MemoryStore
from app.tenancy import context

ORG, OWNER, OTHER = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())


@pytest.fixture
def client(monkeypatch):
    store = MemoryStore()

    class Teams:
        async def get_member_role(self, org_id, user_id):
            return "member" if org_id == ORG and user_id in (OWNER, OTHER) else None

    monkeypatch.setattr(context, "get_tenancy_service", Teams)
    monkeypatch.setattr(cr, "ai_rate_limit", lambda *_, **__: None)
    monkeypatch.setattr(cr, "require_rate_limit", lambda *_, **__: None)
    executed = []

    class Q(cq.RenderQueue):
        async def execute(self, job, store_):
            executed.append(job)
            job.status = "done"

    q = Q()
    monkeypatch.setattr(cr, "QUEUE", q)
    app = FastAPI()
    app.include_router(cr.router)

    async def user(request: cr.Request):
        return {"id": request.headers.get("X-Fixture-User", OWNER), "email": "qa@example.test"}

    app.dependency_overrides[context.get_current_user] = user
    app.dependency_overrides[cr.get_store] = lambda: store
    transport = ASGITransport(app=app)
    return AsyncClient(transport=transport, base_url="http://test", headers={"X-Organization-Id": ORG}), store, executed


@pytest.mark.asyncio
async def test_create_plan_edit_and_render(client):
    c, store, executed = client
    async with c:
        r = await c.post("/api/cinema/projects", json={"idea": "فنار وروبوت", "use_ai_writer": False})
        assert r.status_code == 201, r.text
        p = r.json()
        assert len(p["scenes"]) == 5 and p["status"] == "planned"
        assert all("clip" not in s for s in p["scenes"])
        pid = p["id"]
        r = await c.patch(f"/api/cinema/projects/{pid}/scenes/s2", json={"camera": "orbit", "narration": "جديد"})
        assert r.status_code == 200 and r.json()["camera"] == "orbit" and r.json()["version"] == 2
        r = await c.post(f"/api/cinema/projects/{pid}/estimate")
        assert r.json()["usd"] == 0.0 and r.json()["needs_approval"] is False
        r = await c.post(f"/api/cinema/projects/{pid}/render", json={"quality": "preview"})
        assert r.status_code == 202
        r = await c.get("/api/cinema/projects")
        assert [x["id"] for x in r.json()] == [pid]
        for _ in range(20):
            if executed:
                break
            await asyncio.sleep(0.01)
        assert executed and executed[0].project_id == pid


@pytest.mark.asyncio
async def test_other_user_cannot_see_or_change_the_project(client):
    c, _, _ = client
    async with c:
        pid = (await c.post("/api/cinema/projects", json={"idea": "سر الفنار", "use_ai_writer": False})).json()["id"]
        other = {"X-Fixture-User": OTHER}
        assert (await c.get(f"/api/cinema/projects/{pid}", headers=other)).status_code == 404
        assert (await c.patch(f"/api/cinema/projects/{pid}/scenes/s1", json={"camera": "pan"}, headers=other)).status_code == 404
        assert (await c.post(f"/api/cinema/projects/{pid}/render", json={}, headers=other)).status_code == 404
        assert (await c.get(f"/api/cinema/projects/{pid}/versions/1/video", headers=other)).status_code == 404
        assert (await c.delete(f"/api/cinema/projects/{pid}", headers=other)).status_code == 404
        assert (await c.get("/api/cinema/projects", headers=other)).json() == []


@pytest.mark.asyncio
async def test_free_project_cannot_be_approved_and_unknown_price_is_refused(client, monkeypatch):
    c, store, _ = client
    async with c:
        pid = (await c.post("/api/cinema/projects", json={"idea": "مجاني", "use_ai_writer": False})).json()["id"]
        r = await c.post(f"/api/cinema/projects/{pid}/approvals", json={"provider": "kling", "usd": 1, "confirm": True})
        assert r.status_code == 409
        state, rev = await store.get(ORG, OWNER, pid)
        state["provider"] = "kling"
        await store.save(ORG, OWNER, state, rev)
        monkeypatch.delenv("FLOW_VIDEO_PRICE_KLING_PER_SEC", raising=False)
        r = await c.post(f"/api/cinema/projects/{pid}/render", json={})
        assert r.status_code == 402
        r = await c.post(f"/api/cinema/projects/{pid}/approvals", json={"provider": "kling", "usd": 5, "confirm": True})
        assert r.status_code == 409   # no known price: nothing can be approved


@pytest.mark.asyncio
async def test_character_library_and_capabilities(client):
    c, _, _ = client
    async with c:
        r = await c.post("/api/cinema/characters", json={"name": "Amal", "outfit": "green coat"})
        assert r.status_code == 201 and r.json()["signature"].startswith("Amal")
        lib_id = r.json()["library_id"]
        pid = (await c.post("/api/cinema/projects", json={"idea": "قصة", "use_ai_writer": False,
                                                          "library_characters": [lib_id]})).json()
        assert pid["characters"][0]["name"] == "Amal"
        caps = (await c.get("/api/cinema/capabilities")).json()
        assert "model_lab" in caps and caps["commercial_providers"]
        assert all(p["requires_approval"] for p in caps["commercial_providers"])


@pytest.mark.asyncio
async def test_character_voice_can_be_changed_by_its_owner_only(client):
    c, store, _ = client
    async with c:
        p = (await c.post("/api/cinema/projects", json={"idea": "فنار وروبوت", "use_ai_writer": False, "duration": 300})).json()
        assert p["duration"] == 300
        url = f"/api/cinema/projects/{p['id']}/characters/{p['characters'][0]['id']}"
        r = await c.patch(url, json={"voice_id": "man-2"})
        assert r.status_code == 200 and r.json()["voice"] == "ar+m7:p15:s148"
        assert (await c.patch(url, json={"voice_id": "../../x"})).status_code == 422
        assert (await c.patch(url, json={"voice_id": "man-1"}, headers={"X-Fixture-User": OTHER})).status_code == 404
        assert len((await c.get("/api/cinema/voices")).json()) == 11
        look = f"/api/cinema/projects/{p['id']}/look"
        assert p["look"] == "soft3d" and p["place"] == ""
        r = await c.put(look, json={"look": "story", "place": "oasis"})
        assert r.status_code == 200 and (r.json()["look"], r.json()["place"]) == ("story", "oasis")
        assert [s["version"] for s in r.json()["scenes"]] > [s["version"] for s in p["scenes"]]
        assert (await c.put(look, json={"look": "story", "place": "moonbase"})).status_code == 422
        assert (await c.put(look, json={"look": "flat"}, headers={"X-Fixture-User": OTHER})).status_code == 404
        assert (await c.get("/api/cinema/voices/nobody/sample")).status_code == 404


def _photo(colour=(200, 30, 30)):
    raw = io.BytesIO()
    Image.new("RGB", (640, 360), colour).save(raw, "PNG")
    return raw.getvalue()


@pytest.mark.asyncio
async def test_scene_pictures_belong_to_their_owner(client):
    c, store, _ = client
    async with c:
        p = (await c.post("/api/cinema/projects", json={"idea": "ساحة الرماد", "mode": "action", "scenes": 2,
                                                        "use_ai_writer": False})).json()
        base = f"/api/cinema/projects/{p['id']}"
        ids = []
        for _ in range(4):
            r = await c.post(f"{base}/scenes/s1/pictures", content=_photo())
            assert r.status_code == 201, r.text
            ids.append(r.json()["id"])
        assert (await c.post(f"{base}/scenes/s1/pictures", content=_photo())).status_code == 409
        assert (await c.post(f"{base}/scenes/nope/pictures", content=_photo())).status_code == 404
        assert (await c.post(f"{base}/scenes/s2/pictures", content=b"<script>")).status_code == 422
        assert (await c.post(f"{base}/scenes/s2/pictures", content=b"x" * (cr.MAX_UPLOAD + 1))).status_code == 413
        scenes = (await c.get(base)).json()["scenes"]
        assert scenes[0]["pictures"] == ids and scenes[0]["version"] == 5 and scenes[1]["pictures"] == []
        r = await c.get(f"{base}/pictures/{ids[0]}")
        assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
        other = {"X-Fixture-User": OTHER}
        assert (await c.get(f"{base}/pictures/{ids[0]}", headers=other)).status_code == 404
        assert (await c.post(f"{base}/scenes/s2/pictures", content=_photo(), headers=other)).status_code == 404
        assert (await c.delete(f"{base}/scenes/s1/pictures/{ids[0]}", headers=other)).status_code == 404
        assert (await c.delete(f"{base}/scenes/s1/pictures/{ids[0]}")).status_code == 204
        assert (await c.get(f"{base}/pictures/{ids[0]}")).status_code == 404
        assert (await c.get(base)).json()["scenes"][0]["pictures"] == ids[1:]


@pytest.mark.asyncio
async def test_pictures_are_fetched_for_the_render(tmp_path):
    store = MemoryStore()
    state = {"id": str(uuid.uuid4()), "scenes": []}
    await store.create(ORG, OWNER, state)
    picture = await store.add_picture(ORG, OWNER, state["id"], b"jpeg")
    job = cq.Job(ORG, OWNER, state["id"])
    await cq.RenderQueue._fetch_pictures(job, store, {"scenes": [{"pictures": [picture]}, {}]}, tmp_path / "pics")
    assert (tmp_path / "pics" / f"{picture}.jpg").read_bytes() == b"jpeg"


@pytest.mark.asyncio
async def test_a_ready_story_becomes_a_project(client):
    c, _, _ = client
    async with c:
        listed = (await c.get("/api/cinema/stories")).json()
        assert len(listed) >= 6 and all(s["title"] and s["logline"] for s in listed)
        r = await c.post(f"/api/cinema/stories/{listed[0]['id']}/projects")
        assert r.status_code == 201 and r.json()["title"] == listed[0]["title"] and len(r.json()["scenes"]) == listed[0]["scenes"]
        assert (await c.post("/api/cinema/stories/nope/projects")).status_code == 404
