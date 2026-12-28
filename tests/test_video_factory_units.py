"""Video Factory pure units: provider gateway, storyboard, engines, captions, QA logic."""
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.video_factory import providers as P
from app.video_factory.engines import camera_filter, camera_zoom, character_path, lighting_chain
from app.video_factory.quality import check_continuity
from app.video_factory.renderer import narration_slot, scene_offsets, write_captions
from app.video_factory.storyboard import Storyboard, scene_cache_key


def board(**over):
    base = {"title": "T", "language": "ar", "aspect": "9:16", "transition_seconds": 0.6,
            "scenes": [{"id": f"s{i}", "title": f"S{i}", "seconds": 6.48, "plate": "p",
                        "caption": f"سطر {i}.", "narration": "نص"} for i in range(1, 6)]}
    base.update(over)
    return Storyboard.model_validate(base)


# ── Provider gateway ─────────────────────────────────────────────────────────

def test_only_local_is_ready_without_configuration(monkeypatch):
    monkeypatch.delenv("VIDEO_PROVIDER_OVERRIDES", raising=False)
    recs = {r.id: r for r in P.ProviderGateway().records()}
    assert {"sora", "veo", "kling", "hailuo", "runway", "ltx_video", "wan",
            "hunyuan_video", "comfyui", "flow_local"} <= set(recs)
    assert recs["flow_local"].status == P.READY and recs["flow_local"].cost_per_second_usd == 0
    for pid in ("sora", "kling", "comfyui"):
        assert recs[pid].status == P.ADAPTER_MISSING
        assert recs[pid].cost_per_second_usd is None   # never assumed


def test_missing_ffmpeg_reports_unavailable_and_never_selects_local(monkeypatch):
    monkeypatch.delenv("FLOW_NATIVE_VIDEO", raising=False)
    monkeypatch.setattr(P.shutil, "which", lambda name: None)
    gw = P.ProviderGateway()
    local = gw.get("flow_local")
    assert local.status == P.UNAVAILABLE and "ffmpeg" in local.status_detail
    with pytest.raises(P.NoEligibleProvider) as exc:
        gw.select(needs=["image_to_video"], seconds=6)
    assert any(r["provider"] == "flow_local" and "ffmpeg" in r["reason"] for r in exc.value.rejected)


def test_credentials_alone_do_not_make_a_catalogued_provider_usable(monkeypatch):
    monkeypatch.setenv("KLING_API_KEY", "x")
    rec = P.ProviderGateway().get("kling")
    assert rec.status == P.ADAPTER_MISSING and "KLING_API_KEY is set but unused" in rec.status_detail


def test_overrides_apply_known_fields_only(monkeypatch):
    monkeypatch.setenv("VIDEO_PROVIDER_OVERRIDES", json.dumps(
        {"runway": {"cost_per_second_usd": 0.05, "status": "ready", "adapter": True}}))
    rec = P.ProviderGateway().get("runway")
    assert rec.cost_per_second_usd == 0.05
    assert rec.status == P.ADAPTER_MISSING and rec.adapter is False


def test_select_explains_every_rejection():
    chosen, rejected = P.ProviderGateway().select(needs=["image_to_video"], seconds=6)
    assert chosen.id == "flow_local"
    assert {r["provider"] for r in rejected} >= {"sora", "comfyui"}
    assert all(r["reason"] for r in rejected)


def test_select_rejects_missing_capability_and_long_clips():
    gw = P.ProviderGateway()
    with pytest.raises(P.NoEligibleProvider) as exc:
        gw.select(needs=["text_to_video"], seconds=6)
    assert any("missing capability" in r["reason"] for r in exc.value.rejected)
    with pytest.raises(P.NoEligibleProvider) as exc:
        gw.select(needs=["image_to_video"], seconds=25)
    assert any("too long" in r["reason"] for r in exc.value.rejected if r["provider"] == "flow_local")


def test_unhealthy_provider_is_skipped_until_recovered():
    gw = P.ProviderGateway()
    gw.mark_unhealthy("flow_local", "boom")
    assert gw.get("flow_local").status == P.UNAVAILABLE
    with pytest.raises(P.NoEligibleProvider):
        gw.select(needs=["image_to_video"], seconds=6)
    gw.mark_healthy("flow_local")
    assert gw.select(needs=["image_to_video"], seconds=6)[0].id == "flow_local"


def _priced(monkeypatch, cost):
    """A ready, priced remote provider (adapter flag forced for the test)."""
    real = P._catalogue

    def cat():
        recs = real()
        recs.append(P.ProviderRecord(id="paid", name="Paid", kind="hosted_api",
                                     capabilities=["image_to_video", "camera_control", "text_to_video"],
                                     cost_per_second_usd=cost, max_seconds_per_clip=10,
                                     credential_env="PAID_KEY", adapter=True))
        return recs
    monkeypatch.setattr(P, "_catalogue", cat)
    monkeypatch.setenv("PAID_KEY", "k")


def test_budget_blocks_paid_provider(monkeypatch):
    _priced(monkeypatch, 0.5)
    gw = P.ProviderGateway()
    chosen, _ = gw.select(needs=["text_to_video"], seconds=6, budget_left_usd=10)
    assert chosen.id == "paid"
    with pytest.raises(P.NoEligibleProvider) as exc:
        gw.select(needs=["text_to_video"], seconds=6, budget_left_usd=1)
    assert any("over budget" in r["reason"] for r in exc.value.rejected)


def test_cheapest_wins_unless_preferred(monkeypatch):
    _priced(monkeypatch, 0.5)
    gw = P.ProviderGateway()
    assert gw.select(needs=["image_to_video"], seconds=6, budget_left_usd=10)[0].id == "flow_local"
    assert gw.select(needs=["image_to_video"], seconds=6, budget_left_usd=10, preferred="paid")[0].id == "paid"


# ── Storyboard ───────────────────────────────────────────────────────────────

def test_total_seconds_accounts_for_crossfades():
    assert board().total_seconds() == 30.0


def test_storyboard_validation():
    with pytest.raises(ValidationError):
        board(scenes=[{"id": "a", "title": "x", "plate": "p"}, {"id": "a", "title": "y", "plate": "p"}])
    with pytest.raises(ValidationError):
        board(transition_seconds=1.9, scenes=[{"id": "a", "title": "x", "plate": "p", "seconds": 3},
                                              {"id": "b", "title": "y", "plate": "p", "seconds": 3}])
    with pytest.raises(ValidationError):
        board(scenes=[{"id": "Bad Id!", "title": "x", "plate": "p"}])


def test_cache_key_ignores_text_but_not_visuals():
    b = board()
    s = b.scenes[0]
    k = lambda sc: scene_cache_key(sc, provider_id="flow_local", quality="final", aspect="9:16",  # noqa: E731
                                   asset_hashes={"plate": "abc"}, engine_version="v")
    base = k(s)
    assert k(s.model_copy(update={"caption": "other", "narration": "other"})) == base
    assert k(s.model_copy(update={"camera": "pan"})) != base
    assert scene_cache_key(s, provider_id="flow_local", quality="final", aspect="9:16",
                           asset_hashes={"plate": "changed"}, engine_version="v") != base


# ── Engines ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("move", ["static", "pan", "tilt", "zoom_in", "zoom_out", "dolly_in",
                                  "dolly_out", "tracking", "orbit", "close_up", "wide_shot"])
def test_camera_filter_has_fixed_output_size(move):
    f = camera_filter(move, 1.0, 1080, 1920, 6.0)
    assert "eval=frame" in f and "crop=1080:1920" in f


def test_zoom_moves_differ():
    assert camera_zoom("static", 1, 6) == "1"
    assert camera_zoom("zoom_in", 1, 6) != camera_zoom("zoom_out", 1, 6)


def test_close_up_characters_extend_below_frame():
    assert "h*0.86" in character_path("bob", 0.5, 6, scale=0.8)
    assert "main_h*0.06" in character_path("none", 0.5, 6, scale=0.3)


def test_lighting_flicker_is_per_frame():
    assert "eval=frame" in lighting_chain("night", True)
    assert "eval=frame" not in lighting_chain("night", False)


# ── Editing / captions ───────────────────────────────────────────────────────

def test_offsets_and_narration_slots():
    b = board()
    assert scene_offsets(b) == [0.0, 5.88, 11.76, 17.64, 23.52]
    assert narration_slot(b, 0) == pytest.approx(6.48 - 0.6 - 0.35 - 0.15)
    assert narration_slot(b, 4) == pytest.approx(6.48 - 0.35 - 0.15)   # last scene: no overlap


def test_arabic_captions_are_rtl_and_escaped(tmp_path: Path):
    b = board()
    b.scenes[0].caption = "نص {\\an8} خطير."
    out = write_captions(b, (1080, 1920), tmp_path / "c.ass")
    text = out.read_text(encoding="utf-8")
    assert "Noto Naskh Arabic" in text
    assert "\u200fنص" in text and "{\\an8}" not in text      # override tags can't be injected
    assert text.count("Dialogue:") == 5


# ── Quality ──────────────────────────────────────────────────────────────────

def test_continuity_detects_drift_and_unknown_characters():
    lib = {"noor": "aaa"}
    ok = check_continuity([{"id": "s1", "assets": {"noor": "aaa"}}], lib)
    assert ok["ok"]
    bad = check_continuity([{"id": "s2", "assets": {"noor": "bbb"}},
                            {"id": "s3", "assets": {"ghost": "x"}}], lib)
    assert not bad["ok"] and len(bad["problems"]) == 2


# ── API surface ──────────────────────────────────────────────────────────────

def test_every_route_requires_an_org_member():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.routers import video_factory as vf_router

    app = FastAPI()
    app.include_router(vf_router.router)
    client = TestClient(app)
    pid = "00000000-0000-0000-0000-000000000001"
    for method, path in [("get", "/api/video-factory/providers"), ("get", "/api/video-factory/projects"),
                         ("post", "/api/video-factory/projects"), ("get", f"/api/video-factory/projects/{pid}"),
                         ("post", f"/api/video-factory/projects/{pid}/render"),
                         ("get", f"/api/video-factory/projects/{pid}/versions/1/video"),
                         ("get", f"/api/video-factory/projects/{pid}/voices/s1/audio"),
                         ("post", f"/api/video-factory/projects/{pid}/voices"),
                         ("post", f"/api/video-factory/projects/{pid}/voices/s1"),
                         ("get", "/api/video-factory/assets")]:
        r = client.request(method.upper(), path, json={} if method == "post" else None)
        assert r.status_code in (401, 403), (method, path, r.status_code)


def test_webvtt_matches_scene_timing(tmp_path: Path):
    from app.video_factory.renderer import write_vtt
    b = board()
    b.scenes[1].caption = "a --> b"
    text = write_vtt(b, tmp_path / "c.vtt").read_text(encoding="utf-8")
    assert text.startswith("WEBVTT")
    assert "00:00:00.300 --> 00:00:06.280" in text
    assert "00:00:06.180 --> 00:00:12.160" in text
    assert "a → b" in text      # cue separator can't be injected


# ── Voice engine ─────────────────────────────────────────────────────────────

def test_voice_engine_prefers_installed_piper_voice(monkeypatch, tmp_path):
    import sys
    import types
    from app.video_factory import renderer
    monkeypatch.setenv("FLOW_MODELS_DIR", str(tmp_path))
    monkeypatch.delenv("VIDEO_FACTORY_VOICE", raising=False)
    assert renderer.voice_engine("ar")[0] == "espeak-ng"            # no voice files yet
    (tmp_path / "piper").mkdir()
    (tmp_path / "piper" / "ar_JO-clartts-medium.onnx").write_bytes(b"x")
    (tmp_path / "piper" / "ar_JO-clartts-medium.onnx.json").write_text("{}")
    monkeypatch.setitem(sys.modules, "piper_tts", types.ModuleType("piper_tts"))
    engine, model, credit = renderer.voice_engine("ar")
    assert engine == "piper:ar_JO-clartts-medium" and model.endswith(".onnx")
    assert "CC BY 4.0" in credit and "ClArTTS" in credit              # attribution travels with it
    assert renderer.voice_engine("en")[0] == "espeak-ng"            # no English neural voice configured
    monkeypatch.setenv("VIDEO_FACTORY_VOICE", "espeak")
    assert renderer.voice_engine("ar")[0] == "espeak-ng"            # operator override


def test_character_creation_requires_native_engine(monkeypatch):
    import asyncio
    from fastapi import HTTPException
    from app.video_factory.pipeline import Owner, VideoFactory
    import uuid
    monkeypatch.delenv("FLOW_NATIVE_VIDEO", raising=False)
    vf = VideoFactory(pool=None, gateway=P.ProviderGateway())
    with pytest.raises(HTTPException) as exc:
        asyncio.run(vf.create_character(Owner(uuid.uuid4(), uuid.uuid4()), name="noor", prompt="a hooded traveller"))
    assert exc.value.status_code == 409 and "FLOW_NATIVE_VIDEO" in exc.value.detail
