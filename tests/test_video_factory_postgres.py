"""Video Factory on a real PostgreSQL (isolated schema). Rendering is replaced by a
fake that writes a placeholder file — these tests cover ownership, approvals,
fallback, budgets and job locking, not video quality (see scripts/video_factory_demo)."""
import json
import os
import uuid

import asyncpg
import pytest
import pytest_asyncio
from fastapi import HTTPException

from app.video_factory import pipeline as PL
from app.video_factory import providers as P
from app.video_factory.pipeline import AwaitingApproval, Owner, VideoFactory
from app.video_factory.schema import init_schema
from app.video_factory.storyboard import ASPECT_SIZES, Storyboard
from test_video_recordings import sample_recording

URL = os.getenv("VIDEO_TEST_DATABASE_URL") or os.getenv("STUDY_TEST_DATABASE_URL")
pytestmark = [pytest.mark.asyncio,
              pytest.mark.skipif(not URL, reason="Isolated VIDEO_TEST_DATABASE_URL not configured")]

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


@pytest_asyncio.fixture
async def pool():
    schema = "vf_test_" + uuid.uuid4().hex
    setup = await asyncpg.connect(URL)
    await setup.execute(f'CREATE SCHEMA "{schema}"')
    p = await asyncpg.create_pool(URL, min_size=1, max_size=4, server_settings={"search_path": schema})
    async with p.acquire() as conn:
        await init_schema(conn)
    try:
        yield p
    finally:
        await p.close()
        await setup.execute(f'DROP SCHEMA "{schema}" CASCADE')
        await setup.close()


def _board(**scene):
    s = {"id": "s1", "title": "A", "seconds": 4, "plate": "bg", "needs": ["image_to_video"]}
    s.update(scene)
    return Storyboard.model_validate({"title": "T", "scenes": [s]})


async def _project(vf, owner, budget=0.0, **scene):
    await vf.add_asset(owner, kind="plate", name="bg", data=PNG)
    p = await vf.create_project(owner, title="T", budget_usd=budget)
    pid = uuid.UUID(p["id"])
    await vf.set_storyboard(owner, pid, _board(**scene))
    return pid


def _owner():
    return Owner(uuid.uuid4(), uuid.uuid4())


@pytest.fixture
def fake_render(monkeypatch):
    calls = []

    async def render(self, provider_id, scene, plates, chars, out, size, tries=1):
        calls.append(provider_id)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"clip")
    monkeypatch.setattr(VideoFactory, "_render_with", render)
    monkeypatch.setattr(PL.qa, "check_clip", lambda *a, **k: {"ok": True, "problems": []})
    return calls


async def _scene(vf, owner, pid, jid, tmp_path):
    async with vf.pool.acquire() as conn:
        prow = await conn.fetchrow("SELECT storyboard FROM video_projects WHERE id=$1", pid)
        plates = await vf._asset_map(conn, owner, "plate")
    board = Storyboard.model_validate_json(prow["storyboard"])
    return await vf._ensure_scene(owner, pid, jid, board.scenes[0], board, ASPECT_SIZES["preview"]["9:16"],
                                  "preview", {}, plates, tmp_path)


async def test_projects_and_assets_are_private_to_their_owner(pool, tmp_path):
    vf = VideoFactory(pool, root=tmp_path)
    alice, bob = _owner(), Owner(uuid.uuid4(), uuid.uuid4())
    pid = await _project(vf, alice)
    same_org_other_user = Owner(alice.org_id, uuid.uuid4())
    for who in (bob, same_org_other_user):
        with pytest.raises(HTTPException) as exc:
            await vf.get_project(who, pid)
        assert exc.value.status_code == 404
        assert await vf.list_projects(who) == []
        assert await vf.list_assets(who) == []
        with pytest.raises(HTTPException):
            await vf.start_render(who, pid)


async def test_asset_validation(pool, tmp_path):
    vf = VideoFactory(pool, root=tmp_path)
    o = _owner()
    for kind, data, code in [("plate", b"GIF89a", 415), ("character", b"\xff\xd8\xff" + b"0" * 10, 415),
                             ("plate", b"", 413), ("video", PNG, 400)]:
        with pytest.raises(HTTPException) as exc:
            await vf.add_asset(o, kind=kind, name="x", data=data)
        assert exc.value.status_code == code


def _spoken_board(count=2):
    return Storyboard.model_validate({"title": "Recorded episode", "language": "en", "scenes": [
        {"id": f"s{i}", "title": f"Line {i}", "plate": "bg", "seconds": 2,
         "narration": f"Original line {i}", "transition_out": "cut"} for i in range(1, count + 1)]})


async def test_private_episode_upload_atomic_split_revision_and_reset(pool, tmp_path):
    vf = VideoFactory(pool, root=tmp_path)
    o = _owner()
    pid = uuid.UUID((await vf.create_project(o, title="Episode"))["id"])
    board = _spoken_board(6)
    p = await vf.set_storyboard(o, pid, board)
    rev = p["storyboard_rev"]
    with pytest.raises(HTTPException) as error:
        await vf.upload_recordings(o, pid, data=sample_recording(1, 1), revision=rev)
    assert error.value.status_code == 422
    assert (await vf.get_project(o, pid))["voice_recordings"] == []
    p = await vf.upload_recordings(o, pid, data=sample_recording(2.8, 1, 1.3, 1.6, 1, 1.2), revision=rev)
    assert len(p["voice_recordings"]) == 6 and all(v["enabled"] for v in p["voice_recordings"])
    assert p["voice_recordings"][0]["effective_seconds"] > 2
    assert p["storyboard"]["scenes"][0]["seconds"] == 2  # don't destroy the original edit
    assert all("audio" not in v for v in p["voice_recordings"])
    audio = await vf.recording_audio(o, pid, "s1")
    assert audio.startswith(b"RIFF")
    for outsider in (_owner(), Owner(o.org_id, uuid.uuid4())):
        with pytest.raises(HTTPException) as err:
            await vf.recording_audio(outsider, pid, "s1")
        assert err.value.status_code == 404
        with pytest.raises(HTTPException) as err:
            await vf.upload_recordings(outsider, pid, data=b"invalid", revision=p["storyboard_rev"], scene_id="s1")
        assert err.value.status_code == 404
    with pytest.raises(HTTPException) as err:
        await vf.set_recording_enabled(o, pid, "s1", revision=rev, enabled=False)
    assert err.value.status_code == 409
    p = await vf.set_recording_enabled(o, pid, "s1", revision=p["storyboard_rev"], enabled=False)
    assert not p["voice_recordings"][0]["enabled"]
    assert p["voice_recordings"][0]["effective_seconds"] == 2
    assert await vf.recording_audio(o, pid, "s1") == audio
    p = await vf.set_recording_enabled(o, pid, "s1", revision=p["storyboard_rev"], enabled=True)
    assert p["voice_recordings"][0]["enabled"]
    await vf.start_render(o, pid, quality="preview")
    with pytest.raises(HTTPException) as err:
        await vf.set_recording_enabled(o, pid, "s1", revision=p["storyboard_rev"], enabled=False)
    assert err.value.status_code == 409


async def test_recording_narration_edit_disables_old_audio_and_archive_can_be_removed(pool, tmp_path):
    vf, o = VideoFactory(pool, root=tmp_path), _owner()
    pid = uuid.UUID((await vf.create_project(o, title="Episode"))["id"])
    board = _spoken_board()
    p = await vf.set_storyboard(o, pid, board)
    p = await vf.upload_recordings(o, pid, data=sample_recording(1.2), revision=p["storyboard_rev"], scene_id="s1")
    old = await vf.recording_audio(o, pid, "s1")
    board.scenes[0].narration = "Different text"
    p = await vf.set_storyboard(o, pid, board)
    assert not p["voice_recordings"][0]["enabled"] and not p["voice_recordings"][0]["can_enable"]
    assert await vf.recording_audio(o, pid, "s1") == old
    with pytest.raises(HTTPException) as err:
        await vf.set_recording_enabled(o, pid, "s1", revision=p["storyboard_rev"], enabled=True)
    assert err.value.status_code == 409
    board.scenes = board.scenes[1:]
    p = await vf.set_storyboard(o, pid, board)
    assert p["voice_recordings"][0]["effective_seconds"] is None
    p = await vf.delete_recording(o, pid, "s1", revision=p["storyboard_rev"])
    assert p["voice_recordings"] == []
    with pytest.raises(HTTPException) as err:
        await vf.recording_audio(o, pid, "s1")
    assert err.value.status_code == 404


async def test_real_recorded_render_without_tts(pool, tmp_path, monkeypatch):
    import subprocess
    from app.video_factory import renderer
    # Real generated color plate, no model weights, provider or paid service.
    plate = tmp_path / "plate.png"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", "color=orange:s=128x128",
                    "-frames:v", "1", "-threads", "1", str(plate)], check=True)
    monkeypatch.setitem(ASPECT_SIZES["preview"], "9:16", (128, 224))
    monkeypatch.setattr(renderer, "tts_available", lambda: False)
    vf, o = VideoFactory(pool, root=tmp_path / "render"), _owner()
    await vf.add_asset(o, kind="plate", name="bg", data=plate.read_bytes())
    pid = uuid.UUID((await vf.create_project(o, title="Episode"))["id"])
    p = await vf.set_storyboard(o, pid, _spoken_board())
    p = await vf.upload_recordings(o, pid, data=sample_recording(2.2, 2.4), revision=p["storyboard_rev"])
    jid = await vf.start_render(o, pid, quality="preview")
    result = await vf.run_job(o, jid)
    assert result["status"] == "succeeded", result
    assert result["cost_usd"] == 0 and result["report"]["voice_engine"] == "recorded"
    assert all(v["tempo"] == 1 for v in result["report"]["voice_sources"].values())
    assert result["seconds"] > 4.5
    assert result["report"]["export"]["ok"] and result["report"]["audio"]["ok"]
    assert (await vf.version_file(o, pid, 1)).is_file()


async def test_recording_http_routes_persist_and_scope(pool, tmp_path, monkeypatch):
    import httpx
    from fastapi import FastAPI
    from app.routers import video_factory as router
    from app.tenancy.context import OrgContext
    vf, o = VideoFactory(pool, root=tmp_path), _owner()
    pid = uuid.UUID((await vf.create_project(o, title="Episode"))["id"])
    p = await vf.set_storyboard(o, pid, _spoken_board())
    app = FastAPI()
    app.include_router(router.router)
    monkeypatch.setattr(router, "_factory", lambda: vf)
    app.dependency_overrides[router._write] = app.dependency_overrides[router._read] = lambda: OrgContext(
        str(o.org_id), str(o.user_id), "qa@example.com", "owner")
    app.dependency_overrides[router._voice_limit] = lambda: None
    path = f"/api/video-factory/projects/{pid}/voices/s1"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        r = await client.post(path, data={"revision": p["storyboard_rev"]}, files={"file": ("line.m4a", sample_recording(1.2), "audio/mp4")})
        assert r.status_code == 200, r.text
        r = await client.get(path + "/audio")
        assert r.status_code == 200 and r.headers["cache-control"] == "private, no-store" and r.content.startswith(b"RIFF")
        app.dependency_overrides[router._read] = lambda: OrgContext(str(o.org_id), str(uuid.uuid4()), "other@example.com", "owner")
        assert (await client.get(path + "/audio")).status_code == 404


async def test_paid_scene_waits_for_approval_then_renders(pool, tmp_path, monkeypatch, fake_render):
    real = P._catalogue
    monkeypatch.setattr(P, "_catalogue", lambda: [r for r in real() if r.id != "flow_local"] + [
        P.ProviderRecord(id="paid", name="Paid", kind="hosted_api", capabilities=["image_to_video"],
                         cost_per_second_usd=0.25, max_seconds_per_clip=10, credential_env="PAID_KEY",
                         adapter=True)])
    monkeypatch.setenv("PAID_KEY", "k")
    vf = VideoFactory(pool, root=tmp_path, gateway=P.ProviderGateway())
    o = _owner()
    pid = await _project(vf, o, budget=5)
    jid = await vf.start_render(o, pid, quality="preview")
    with pytest.raises(AwaitingApproval) as exc:
        await _scene(vf, o, pid, jid, tmp_path)
    assert exc.value.amount == pytest.approx(1.0) and fake_render == []      # nothing spent yet
    with pytest.raises(AwaitingApproval):                                    # no duplicate requests
        await _scene(vf, o, pid, jid, tmp_path)
    async with pool.acquire() as conn:
        assert await conn.fetchval("SELECT COUNT(*) FROM video_approvals WHERE project_id=$1", pid) == 1
    await vf.decide_approval(o, pid, uuid.UUID(exc.value.approval_id), True)
    clip, cost = await _scene(vf, o, pid, jid, tmp_path)
    assert fake_render == ["paid"] and float(cost) == pytest.approx(1.0)
    costs = await vf.costs(o, pid)
    assert costs["spent_usd"] == pytest.approx(1.0)


async def test_outage_falls_back_to_next_provider(pool, tmp_path, monkeypatch, fake_render):
    real = P._catalogue
    monkeypatch.setattr(P, "_catalogue", lambda: real() + [
        P.ProviderRecord(id="fast", name="Fast", kind="hosted_api", capabilities=["image_to_video"],
                         cost_per_second_usd=0.0, max_seconds_per_clip=10, credential_env="FAST_KEY",
                         adapter=True)])
    monkeypatch.setenv("FAST_KEY", "k")
    gw = P.ProviderGateway()
    vf = VideoFactory(pool, root=tmp_path, gateway=gw)
    o = _owner()
    pid = await _project(vf, o)

    def hook(stage, scene_id, attempt):
        if fake_render == [] and attempt == 1:
            fake_render.append("fast(down)")
            raise P.ProviderUnavailable("503 from provider")
    vf.fault_hook = hook
    # Prefer "fast" by making local look slower-ranked: both cost 0, so pin order via exclusion of nothing.
    monkeypatch.setattr(gw, "select", _prefer(gw.select, "fast"))
    jid = await vf.start_render(o, pid, quality="preview")
    await _scene(vf, o, pid, jid, tmp_path)
    assert fake_render == ["fast(down)", "flow_local"]
    assert gw.get("fast").status == P.UNAVAILABLE


def _prefer(select, pid):
    def wrapped(**kw):
        return select(preferred=pid, **kw)
    return wrapped


async def test_retry_limit_is_per_job(pool, tmp_path, fake_render):
    vf = VideoFactory(pool, root=tmp_path)
    o = _owner()
    pid = await _project(vf, o)
    from app.video_factory.renderer import RenderError

    def always(stage, scene_id, attempt):
        raise RenderError("bad frame")
    vf.fault_hook = always
    jid = await vf.start_render(o, pid, quality="preview")
    with pytest.raises(RuntimeError, match="failed 3 times"):
        await _scene(vf, o, pid, jid, tmp_path)
    vf.fault_hook = None   # next job gets fresh tries even though lifetime attempts are 3
    await _scene(vf, o, pid, jid, tmp_path)
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT status, attempts FROM video_scenes WHERE project_id=$1", pid)
    assert row["status"] == "done" and row["attempts"] == 4


async def test_one_active_job_and_locked_edits(pool, tmp_path):
    vf = VideoFactory(pool, root=tmp_path)
    o = _owner()
    pid = await _project(vf, o)
    await vf.start_render(o, pid, quality="preview")
    for call in (vf.start_render(o, pid), vf.set_storyboard(o, pid, _board()),
                 vf.invalidate_scene(o, pid, "s1")):
        with pytest.raises(HTTPException) as exc:
            await call
        assert exc.value.status_code == 409
    assert await vf.cancel(o, pid) is True


async def test_storyboard_edit_resets_only_changed_scenes(pool, tmp_path):
    vf = VideoFactory(pool, root=tmp_path)
    o = _owner()
    pid = await _project(vf, o)
    async with pool.acquire() as conn:
        await conn.execute("UPDATE video_scenes SET status='done', attempts=2 WHERE project_id=$1", pid)
    await vf.set_storyboard(o, pid, Storyboard.model_validate(
        {"title": "T", "transition_seconds": 0.5, "scenes": [
            {"id": "s1", "title": "A", "seconds": 4, "plate": "bg", "needs": ["image_to_video"]},
            {"id": "s2", "title": "B", "seconds": 4, "plate": "bg"}]}))
    p = await vf.get_project(o, pid)
    st = {s["scene_id"]: (s["status"], s["attempts"]) for s in p["scenes"]}
    assert st == {"s1": ("done", 2), "s2": ("pending", 0)}
    assert json.loads(json.dumps(p))["storyboard_rev"] == 2


async def test_queue_claim_is_atomic_and_stale_jobs_recover(pool, tmp_path, monkeypatch):
    import asyncio
    vf = VideoFactory(pool, root=tmp_path)
    o = _owner()
    pid = await _project(vf, o)
    jid = await vf.start_render(o, pid, quality="preview")
    assert await vf.next_queued() == (o, jid)

    async def produce(self, owner, pid_, jid_, quality):
        await asyncio.sleep(0.05)
        return {}
    monkeypatch.setattr(VideoFactory, "_produce", produce)
    results = await asyncio.gather(vf.run_job(o, jid), vf.run_job(o, jid), return_exceptions=True)
    ok = [r for r in results if isinstance(r, dict)]
    lost = [r for r in results if isinstance(r, HTTPException)]
    assert len(ok) == 1 and ok[0]["status"] == "succeeded" and len(lost) == 1 and lost[0].status_code == 409
    assert await vf.next_queued() is None

    jid2 = await vf.start_render(o, pid, quality="preview")
    async with pool.acquire() as conn:
        await conn.execute("UPDATE video_jobs SET status='running', started_at=NOW() - interval '2 hours' "
                           "WHERE id=$1", jid2)
    assert await vf.recover_stale(older_than_s=3600) == 1
    p = await vf.get_project(o, pid)
    assert p["status"] == "failed" and "render again" in p["last_error"]
    await vf.start_render(o, pid, quality="preview")   # project can be rendered again


async def test_cache_hit_keeps_the_reused_render_measurements(pool, tmp_path, fake_render):
    vf = VideoFactory(pool, root=tmp_path)
    o = _owner()
    pid = await _project(vf, o)
    jid = await vf.start_render(o, pid, quality="preview")

    async def native_like(self, provider_id, scene, plates, chars, out, size, tries=1):
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"clip")
        return {"prompt_alignment": 0.33}
    VideoFactory._render_with, original = native_like, VideoFactory._render_with
    try:
        await _scene(vf, o, pid, jid, tmp_path)
        await _scene(vf, o, pid, jid, tmp_path)      # second time: cache hit
    finally:
        VideoFactory._render_with = original
    async with pool.acquire() as conn:
        qa_row = json.loads(await conn.fetchval("SELECT qa FROM video_scenes WHERE project_id=$1", pid))
        items = [r["item"] for r in await conn.fetch("SELECT item FROM video_cost_ledger WHERE project_id=$1 ORDER BY id", pid)]
    assert items == ["scene_render", "cache_hit"]
    assert qa_row["native"]["prompt_alignment"] == 0.33
