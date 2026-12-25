"""Paid real acting: never above the approval, never twice, and only for the platform's owner."""
import asyncio
import json
import shutil
import subprocess
import uuid
from pathlib import Path

import httpx
import pytest

from app.cinema import acting, composer, pipeline
from app.cinema import router as cr
from tests.test_cinema_router import ORG, OTHER, OWNER, _photo, client  # noqa: F401 — fixture

HAS_FFMPEG = all(map(shutil.which, ("ffmpeg", "ffprobe")))
LISTING = {"data": [
    {"id": "google/veo-3.1-lite", "supported_frame_images": ["first_frame"],
     "pricing_skus": {"duration_seconds_with_audio_720p": "0.05", "duration_seconds_without_audio_720p": "0.03"}},
    {"id": "x-ai/grok-imagine-video-1.5-lite", "supported_frame_images": ["first_frame"],
     "pricing_skus": {"cents_per_image_input": "1", "cents_per_video_output_second_720p": "3"}},
    {"id": "alibaba/wan-3.0", "supported_frame_images": ["first_frame"], "pricing_skus": {"something_new": "1"}},
]}


class Studio:
    """A stand-in for the acting service that counts what it is asked to make."""

    def __init__(self, clip=b"clip", fail=None):
        self.sent, self.clip, self.fail, self.listing = [], clip, fail, LISTING

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        assert request.url.host == "openrouter.ai"
        if path.endswith("/videos/models"):
            return httpx.Response(200, json=self.listing)
        assert request.headers["authorization"] == "Bearer test-key"
        if request.method == "POST":
            self.sent.append(json.loads(request.content))
            if self.fail == "refuse":
                return httpx.Response(402, json={"error": {"code": 402, "message": "no credit"}})
            if self.fail == "break":
                raise httpx.ReadTimeout("gone")
            return httpx.Response(202, json={"id": f"job-{len(self.sent)}", "polling_url": "x", "status": "pending"})
        if path.endswith("/content"):
            return httpx.Response(200, content=self.clip)
        if self.fail == "job":
            return httpx.Response(200, json={"status": "failed", "error": "blocked"})
        return httpx.Response(200, json={"status": "completed", "usage": {"cost": 0.2}})

    def http(self):
        return httpx.AsyncClient(transport=httpx.MockTransport(self))


@pytest.fixture(autouse=True)
def connected(monkeypatch):
    monkeypatch.setenv(acting.KEY_ENV, "test-key")
    monkeypatch.setattr(acting, "_PRICES", (0.0, {}))
    monkeypatch.setattr(acting, "POLL_SECONDS", 0)


def film(voice="actor", key="veo-lite", scenes=2):
    state = pipeline.new_project("مواجهة هادئة", duration=5.5 * scenes, scenes=scenes)
    asyncio.run(pipeline.plan(state))
    acting.choose(state, key, voice, acting.read_prices(LISTING)[key])
    return state


def approve(state):
    state["actor"]["ceiling"] = state["cost"]["spent_usd"] + pipeline.estimate(state)["usd"]


def context(tmp_path, studio, kept=None):
    kept = {} if kept is None else kept

    async def load(key):
        return kept.get(key)

    async def save(key, data):
        kept[key] = data

    return pipeline.RenderContext(workdir=tmp_path, http=studio.http(), load_take=load, save_take=save,
                                  picture_link=lambda p: f"https://flow.test/{p}")


def test_prices_come_from_the_provider_and_unclear_ones_are_left_out():
    found = acting.read_prices(LISTING)
    assert found == {"veo-lite": {"sound": 0.05, "silent": 0.03, "image": 0.0},
                     "grok-lite": {"sound": 0.03, "silent": 0.03, "image": 0.01}}
    state = film()
    assert [s["duration"] for s in state["scenes"]] == [6.0, 6.0]      # lengths the model can perform
    est = pipeline.estimate(state)
    assert est["usd"] == pytest.approx(0.6) and est["needs_approval"] and est["clips"] == 2
    assert pipeline.estimate(film("flow"))["usd"] == pytest.approx(0.36)


def test_the_direction_reaches_the_performer():
    state = film()
    scene = state["scenes"][0]
    scene.update(acting="She swallows, then lifts her chin.", dialogue=[{"character": "سلمى", "line": "لن أرحل."}])
    text = acting.prompt(state, scene)
    assert "She swallows" in text and '"لن أرحل."' in text and "never a still picture" in text
    state["actor"]["voice"] = "flow"
    assert "لن أرحل" not in acting.prompt(state, scene)


def test_nothing_is_sent_without_approval(tmp_path):
    studio, state = Studio(), film()
    with pytest.raises(pipeline.ApprovalRequired):
        asyncio.run(pipeline.render(state, context(tmp_path, studio)))
    assert studio.sent == [] and state["cost"]["spent_usd"] == 0


def test_a_price_rise_stops_before_spending(tmp_path):
    studio, state = Studio(), film()
    approve(state)
    studio.listing = {"data": [{**LISTING["data"][0], "pricing_skus": {
        "duration_seconds_with_audio_720p": "0.40", "duration_seconds_without_audio_720p": "0.20"}}]}
    with pytest.raises(pipeline.ApprovalRequired):
        asyncio.run(pipeline.render(state, context(tmp_path, studio)))
    assert studio.sent == [] and state["cost"]["spent_usd"] == 0
    assert pipeline.estimate(state)["usd"] == pytest.approx(4.8) and state["status"] == "awaiting_approval"


@pytest.mark.parametrize("fail,spent,words", [("refuse", 0, "no credit"), ("job", 0, "blocked"), ("break", 0.3, "activity page")])
def test_failures_are_explained_and_never_bought_again(tmp_path, fail, spent, words):
    studio, state = Studio(fail=fail), film(scenes=1)
    approve(state)
    with pytest.raises(acting.ActingError, match=words):
        asyncio.run(pipeline.render(state, context(tmp_path, studio)))
    assert len(studio.sent) == 1 and state["cost"]["spent_usd"] == pytest.approx(spent)
    if fail == "break":   # it may have been paid for: Flow must not send it again by itself
        state["actor"]["ceiling"] = 99
        with pytest.raises(acting.ActingError, match="may already"):
            asyncio.run(pipeline.render(state, context(tmp_path, studio)))
        assert len(studio.sent) == 1


def test_a_restart_collects_the_running_job_instead_of_buying_again(tmp_path):
    studio, state = Studio(), film(scenes=1)
    approve(state)
    scene = state["scenes"][0]

    async def go():
        async def save():
            pass
        async with studio.http() as http:
            await acting.start(state, scene, save, None, http)
            again = json.loads(json.dumps(state))          # the server restarted here
            await acting.start(again, again["scenes"][0], save, None, http)
            await acting.finish(again, again["scenes"][0], save, tmp_path / "x.mp4", lambda: None, http)
            return again
    again = asyncio.run(go())
    assert len(studio.sent) == 1 and (tmp_path / "x.mp4").read_bytes() == b"clip"
    assert again["cost"]["spent_usd"] == pytest.approx(0.2)                 # the real cost replaces the reserved one
    assert pipeline.estimate(again)["usd"] == 0 and not pipeline.estimate(again)["needs_approval"]


@pytest.mark.skipif(not HAS_FFMPEG, reason="Requires FFmpeg")
@pytest.mark.parametrize("voice", ["actor", "flow"])
def test_a_performed_film_is_edited_and_reused(tmp_path, voice):
    raw = tmp_path / "performed.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=1280x720:r=24:d=6", "-f", "lavfi",
                    "-i", "sine=f=440:d=6", "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "ultrafast", str(raw)], check=True)
    studio, state, kept = Studio(raw.read_bytes()), film(voice), {}
    state["scenes"][0]["pictures"] = ["pic"]
    approve(state)
    asyncio.run(pipeline.render(state, context(tmp_path / "a", studio, kept)))
    assert state["status"] == "done", state["events"]
    assert len(studio.sent) == len(kept) == 2
    first = studio.sent[0]
    assert first["frame_images"][0] == {"type": "image_url", "frame_type": "first_frame", "image_url": {"url": "https://flow.test/pic"}}
    assert first["generate_audio"] is (voice == "actor") and first["duration"] == 6 and "frame_images" not in studio.sent[1]
    path = Path(state["versions"][-1]["path"])
    assert abs(float(composer.probe(path)["format"]["duration"]) - 11.5) < 0.3 and composer.loudness(path)["mean_db"] > -40
    # A new narration, another quality and a wiped disk reuse the paid clips.
    pipeline.edit_scene(state, "s1", {"narration": "سطر آخر."})
    asyncio.run(pipeline.render(state, context(tmp_path / "b", studio, kept)))
    assert state["status"] == "done" and len(studio.sent) == 2
    # Asking for a new performance needs a new approval.
    pipeline.mark_for_regeneration(state, "s1")
    assert pipeline.estimate(state)["needs_approval"] and pipeline.estimate(state)["clips"] == 1


def test_picture_links_are_signed_and_expire(monkeypatch):
    token = acting.frame_token("o", "u", "p", "pic")
    assert acting.open_frame_token(token) == ("o", "u", "p", "pic")
    data, sig = token.split(".")
    for bad in ("", "x", data, f"{data}.{'0' * 64}", f"{data[:-2]}AA.{sig}", "é.é"):
        assert acting.open_frame_token(bad) is None
    now = acting.time.time()
    monkeypatch.setattr(acting.time, "time", lambda: now + acting.LINK_SECONDS + 1)
    assert acting.open_frame_token(token) is None


@pytest.mark.asyncio
async def test_only_the_platform_owner_can_spend(client, monkeypatch):  # noqa: F811
    c, store, _ = client

    async def admin(ctx):
        return ctx.user_id == OWNER

    async def price(http=None):
        return acting.read_prices(LISTING)

    monkeypatch.setattr(cr, "_may_spend", admin)
    monkeypatch.setattr(acting, "prices", price)
    async with c:
        other = {"X-Fixture-User": OTHER}
        theirs = (await c.post("/api/cinema/projects", json={"idea": "قصة", "use_ai_writer": False}, headers=other)).json()["id"]
        assert (await c.put(f"/api/cinema/projects/{theirs}/engine", json={"engine": "acting"}, headers=other)).status_code == 403
        assert (await c.get("/api/cinema/capabilities", headers=other)).json()["acting"]["allowed"] is False
        state, rev = await store.get(ORG, OTHER, theirs)
        acting.choose(state, "veo-lite", "actor", acting.read_prices(LISTING)["veo-lite"])
        await store.save(ORG, OTHER, state, rev)
        assert (await c.post(f"/api/cinema/projects/{theirs}/render", json={}, headers=other)).status_code == 403

        base = f"/api/cinema/projects/{(await c.post('/api/cinema/projects', json={'idea': 'قصة', 'use_ai_writer': False})).json()['id']}"
        assert (await c.put(f"{base}/engine", json={"engine": "acting", "actor": "wan"})).status_code == 409   # no clear price
        r = await c.put(f"{base}/engine", json={"engine": "acting"})
        usd = r.json()["estimate"]["usd"]
        assert r.status_code == 200 and usd > 0 and r.json()["estimate"]["needs_approval"]
        assert (await c.post(f"{base}/render", json={})).status_code == 402
        for amount in (usd - 0.02, usd + 5):
            assert (await c.post(f"{base}/approvals", json={"provider": "acting", "usd": amount, "confirm": True})).status_code == 409
        approval = {"provider": "acting", "usd": usd, "confirm": True}
        assert (await c.post(f"{base}/approvals", json=approval)).status_code == 201
        assert (await c.post(f"{base}/approvals", json=approval)).status_code == 409   # already approved: it cannot add up
        state, _ = await store.get(ORG, OWNER, base.rsplit("/", 1)[1])
        assert state["actor"]["ceiling"] == pytest.approx(usd)
        assert (await c.post(f"{base}/render", json={})).status_code == 202
        monkeypatch.delenv(acting.KEY_ENV)
        assert (await c.put(f"{base}/engine", json={"engine": "flow"})).json()["estimate"]["usd"] == 0
        assert (await c.put(f"{base}/engine", json={"engine": "acting"})).status_code == 409


@pytest.mark.asyncio
async def test_the_acting_service_can_open_one_picture_only(client):  # noqa: F811
    c, _, _ = client
    async with c:
        pid = (await c.post("/api/cinema/projects", json={"idea": "قصة", "use_ai_writer": False})).json()["id"]
        pic = (await c.post(f"/api/cinema/projects/{pid}/scenes/s1/pictures", content=_photo())).json()["id"]
        r = await c.get(f"/api/cinema/frames/{acting.frame_token(ORG, OWNER, pid, pic)}")
        assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
        assert (await c.get(f"/api/cinema/frames/{acting.frame_token(ORG, OTHER, pid, pic)}")).status_code == 404
        assert (await c.get(f"/api/cinema/frames/{uuid.uuid4()}")).status_code == 404
