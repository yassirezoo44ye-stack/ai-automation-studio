"""Native video engines that need only OpenCV/NumPy (no model weights, no torch).

Model-backed engines (text-to-video, depth, Real-ESRGAN, CLIP) are exercised by
scripts/video_factory_demo/run_native.py on a host that has them installed.
"""
import json
import os

import pytest

cv2 = pytest.importorskip("cv2")
np = pytest.importorskip("numpy")

from app.native_video import intelligence, registry, vision  # noqa: E402
from app.video_factory import providers as P  # noqa: E402
from app.video_factory.storyboard import Scene  # noqa: E402


def moving_square(n=6, w=96, h=64, step=4):
    frames = []
    for i in range(n):
        f = np.full((h, w, 3), 40, np.uint8)
        cv2.rectangle(f, (10 + i * step, 20), (30 + i * step, 40), (230, 200, 90), -1)
        frames.append(f)
    return frames


def test_interpolation_inserts_frames_and_places_motion_between():
    a, b = moving_square(2, step=8)
    out = vision.interpolate([a, b], 4)
    assert len(out) == 5
    assert out[0] is a and out[-1] is b
    xs = [np.nonzero(f[30, :, 0] > 150)[0].mean() for f in out]   # square centre (B channel, BGR)
    assert xs == sorted(xs)                                       # moves monotonically
    assert abs(xs[2] - (xs[0] + xs[-1]) / 2) < 2.5                # midpoint lands mid-way


def test_interpolate_factor_one_is_identity():
    fr = moving_square(3)
    assert vision.interpolate(fr, 1) == fr


def test_edge_repair_finds_decoder_seams_and_crops_all_frames_equally():
    fr = []
    for i in range(3):
        f = np.full((64, 48, 3), 120, np.uint8)
        f[-3:] = 5                      # dark seam, 3 rows at the bottom
        f[:, -(1 + i % 2):] = 250       # bright seam on the right, 1–2 columns
        fr.append(f)
    out, d = vision.repair_edges(fr)
    assert d == {"top": 0, "bottom": 4, "left": 0, "right": 2}   # 3 rows of seam + 1 to keep height even
    assert {o.shape for o in out} == {(60, 46, 3)}
    assert vision.edge_defects(out) == {"top": 0, "bottom": 0, "left": 0, "right": 0}


def test_clean_frames_are_not_cropped():
    fr = [np.full((32, 32, 3), 100, np.uint8)]
    out, d = vision.repair_edges(fr)
    assert out is fr and not any(d.values())


def test_depth_parallax_moves_near_and_far_in_opposite_directions():
    h, w = 64, 96
    img = np.zeros((h, w, 3), np.uint8)
    img[..., 0] = (np.arange(w) * 2).astype(np.uint8)    # pixel value encodes its source column
    depth = np.full((h, w), 0.5, np.float32)
    depth[:16], depth[-16:] = 0.0, 1.0                     # far top band, near bottom band
    frames = vision.depth_parallax(img, depth, frames=5, move="pan", strength=1.0)
    assert len(frames) == 5 and frames[0].dtype == np.uint8
    col = slice(30, 60)
    shift = lambda rows: float(frames[-1][rows, col, 0].astype(int).mean() - frames[0][rows, col, 0].astype(int).mean())  # noqa: E731
    near, far, mid = shift(slice(h - 4, h)), shift(slice(0, 4)), shift(slice(30, 34))
    assert near * far < 0                    # opposite directions around the mid depth
    assert abs(mid) < min(abs(near), abs(far))


def test_tracking_follows_features():
    t = vision.track_points(moving_square(6), max_points=20)
    assert t["tracked"] > 0 and t["survival"] > 0.5 and t["mean_drift_px"] > 1


def test_visual_facts():
    f = np.zeros((90, 160, 3), np.uint8)
    f[:, :, 2] = 200                       # warm (red) light
    cv2.circle(f, (53, 30), 10, (255, 255, 255), -1)  # subject near a thirds point
    facts = intelligence.frame_facts(f)
    assert facts["warmth"] > 0.5
    assert facts["thirds_distance"] < 0.12
    clip = intelligence.clip_facts(moving_square(5))
    assert clip["frames"] == 5 and clip["mean_motion_px"] > 0 and clip["flicker"] >= 0


def test_registry_records_licences_and_hardware():
    ids = {m.id for m in registry.MODELS}
    assert {"wan2_1_t2v_1_3b", "ltx_video_2b", "hunyuan_video", "flux_1_schnell",
            "animatediff_lightning_4step", "real_esrgan_x2", "rife"} <= ids
    for m in registry.MODELS:
        assert m.license and m.commercial and m.min_ram_gb > 0
    assert registry.get("wan2_1_t2v_1_3b").gpu_required
    assert not registry.get("animatediff_lightning_4step").gpu_required
    assert "10M" in registry.get("ltx_video_2b").commercial
    assert "EU" in registry.get("hunyuan_video").commercial


def test_flow_native_needs_opt_in_and_a_built_model(monkeypatch, tmp_path):
    monkeypatch.delenv("FLOW_NATIVE_VIDEO", raising=False)
    assert P.ProviderGateway().get("flow_native").status == P.NOT_CONFIGURED
    monkeypatch.setenv("FLOW_NATIVE_VIDEO", "1")
    monkeypatch.setenv("FLOW_MODELS_DIR", str(tmp_path))
    rec = P.ProviderGateway().get("flow_native")
    assert rec.status == P.NOT_CONFIGURED and "build-t2v" in rec.status_detail
    (tmp_path / "flow-t2v-merged").mkdir()
    (tmp_path / "flow-t2v-merged" / "flow_version.json").write_text(json.dumps({"weights_sha256": "ab" * 32}))
    rec = P.ProviderGateway().get("flow_native")
    assert rec.status == P.READY and rec.cost_per_second_usd == 0
    assert P.native_model_version() == "ab" * 8
    chosen, _ = P.ProviderGateway().select(needs=["text_to_video"], seconds=6)
    assert chosen.id == "flow_native"


def test_text_to_video_scenes_validate_their_inputs():
    s = Scene(id="a", title="A", mode="t2v", prompt="a lantern in the desert at night")
    assert s.needs == ["text_to_video"] and s.plate is None
    with pytest.raises(ValueError):
        Scene(id="b", title="B", mode="t2v", prompt="short")
    with_identity = Scene(id="c", title="C", mode="t2v", prompt="a lantern in the desert",
                          characters=[{"character_id": "noor"}])        # one reference = identity
    assert with_identity.characters[0].character_id == "noor"
    with pytest.raises(ValueError):
        Scene(id="c2", title="C", mode="t2v", prompt="a lantern in the desert",
              characters=[{"character_id": "noor"}, {"character_id": "sami"}])
    with pytest.raises(ValueError):
        Scene(id="d", title="D", mode="i2v_depth")
    assert Scene(id="e", title="E", plate="p").needs == ["image_to_video", "camera_control"]


@pytest.mark.skipif(not os.getenv("FLOW_NATIVE_MODELS_TEST"), reason="needs installed native models")
def test_worker_profile_runs():
    import subprocess
    import sys
    out = subprocess.run([sys.executable, "-m", "app.native_video.worker", "profile"],
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0 and json.loads(out.stdout)["t2v_installed"]


def test_edge_repair_removes_painted_border_bands():
    fr = []
    for _ in range(2):
        f = np.full((512, 288, 3), 120, np.uint8)     # generation size
        f[:, :5] = 20                    # 5-px dark band on the left (a painted frame)
        f[:4] = 20                       # 4-px band on top
        fr.append(f)
    out, d = vision.repair_edges(fr)
    assert d["left"] >= 5 and d["top"] >= 4 and d["right"] <= 1 and d["bottom"] <= 1   # <=1: even-size padding
    assert out[0].shape[0] % 2 == 0 and out[0].shape[1] % 2 == 0
    assert out[0][:, :3].mean() > 100 and out[0][:3].mean() > 100


def test_bands_wider_than_the_limit_are_left_alone():
    f = np.full((512, 288, 3), 120, np.uint8)
    f[:, :60] = 20                       # wide dark area: content, not a border
    _, d = vision.repair_edges([f])
    assert d["left"] == 0


def test_repair_always_returns_even_sizes():
    for h, w in ((511, 287), (64, 47), (33, 33)):
        out, _ = vision.repair_edges([np.full((h, w, 3), 90, np.uint8)])
        assert out[0].shape[0] % 2 == 0 and out[0].shape[1] % 2 == 0
