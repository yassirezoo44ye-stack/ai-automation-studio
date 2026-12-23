"""Native vision engines: depth, depth-parallax image-to-video, optical-flow
frame interpolation, super-resolution, and motion tracking.

All frames are uint8 BGR numpy arrays (OpenCV convention).
"""
from __future__ import annotations

import os
import time
from pathlib import Path

import cv2
import numpy as np

from app.native_video import registry
from app.native_video.resources import models_dir_root, require


def _hub_cache() -> str:
    return os.path.join(models_dir_root(), "hub")


def read_frames(folder: Path) -> list[np.ndarray]:
    files = sorted(folder.glob("f*.png"))
    if not files:
        raise RuntimeError(f"no frames in {folder}")
    return [cv2.imread(str(f), cv2.IMREAD_COLOR) for f in files]


def write_frames(frames: list[np.ndarray], folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob("f*.png"):
        old.unlink()
    for i, fr in enumerate(frames):
        cv2.imwrite(str(folder / f"f{i:04d}.png"), fr, [cv2.IMWRITE_PNG_COMPRESSION, 1])


# ── Artifact repair ──────────────────────────────────────────────────────────

def edge_defects(frames: list[np.ndarray], max_px: int = 8, tol: float = 12.0,
                 max_band: float = 0.06) -> dict[str, int]:
    """Pixels to remove at each edge: decoder seams and drawn border bands.

    Seam: outermost lines whose brightness breaks from the image just inside.
    Band: a uniform strip (up to `max_band` of the side) that differs from the
    interior, e.g. a letterbox or film frame the model painted. Measured on
    every frame; the worst case wins so all frames crop identically.
    """
    worst = {"top": 0, "bottom": 0, "left": 0, "right": 0}
    for fr in frames:
        g = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY).astype(np.float32)
        lines = {"top": g.mean(axis=1), "bottom": g.mean(axis=1)[::-1],
                 "left": g.mean(axis=0), "right": g.mean(axis=0)[::-1]}
        for side, v in lines.items():
            n = 0
            while n < max_px and abs(float(v[n]) - float(v[n + 4])) > tol:
                n += 1
            limit = max(1, int(len(v) * max_band))
            ref = float(np.median(v[limit:limit + 16]))
            band = 0
            while band < limit and abs(float(v[band]) - ref) > tol and abs(float(v[band]) - float(v[0])) < tol:
                band += 1
            if 3 < band < limit and abs(float(v[band + 2]) - ref) <= tol * 1.5:
                n = max(n, band + 2)              # +2 removes the soft transition line
            worst[side] = max(worst[side], n)
    return worst


def repair_edges(frames: list[np.ndarray], max_px: int = 8) -> tuple[list[np.ndarray], dict[str, int]]:
    d = edge_defects(frames, max_px)
    h, w = frames[0].shape[:2]
    # Keep both sides even: super-resolution and H.264 need even dimensions.
    if (h - d["top"] - d["bottom"]) % 2:
        d["bottom"] += 1
    if (w - d["left"] - d["right"]) % 2:
        d["right"] += 1
    if not any(d.values()):
        return frames, d
    out = [f[d["top"]:h - d["bottom"], d["left"]:w - d["right"]] for f in frames]
    return out, d


# ── Depth (Depth-Anything-V2-Small) ──────────────────────────────────────────

class DepthEngine:
    """Relative depth, 0 (far) … 1 (near)."""

    def __init__(self):
        import torch
        from transformers import AutoImageProcessor, AutoModelForDepthEstimation
        card = registry.get("depth_anything_v2_small")
        require(ram_gb=card.min_ram_gb)
        self.torch = torch
        self.proc = AutoImageProcessor.from_pretrained(card.repo, cache_dir=_hub_cache())
        self.model = AutoModelForDepthEstimation.from_pretrained(card.repo, cache_dir=_hub_cache()).eval()

    def __call__(self, bgr: np.ndarray) -> np.ndarray:
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        inputs = self.proc(images=rgb, return_tensors="pt")
        with self.torch.no_grad():
            pred = self.model(**inputs).predicted_depth[0].float().numpy()
        d = cv2.resize(pred, (bgr.shape[1], bgr.shape[0]), interpolation=cv2.INTER_CUBIC)
        d -= d.min()
        return d / max(float(d.max()), 1e-6)


def depth_parallax(image: np.ndarray, depth: np.ndarray, *, frames: int, move: str = "dolly_in",
                   strength: float = 1.0) -> list[np.ndarray]:
    """Image → video: a virtual camera moves through the scene, near pixels shift more than far ones.

    Backward warping with cv2.remap; disocclusions are filled by edge replication
    (visible as stretching at large strengths — keep strength ≤ ~1.2).
    """
    h, w = depth.shape
    d = cv2.GaussianBlur(depth.astype(np.float32), (0, 0), 3)
    xs, ys = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
    cx, cy = w / 2, h / 2
    out = []
    for i in range(frames):
        p = 0.5 - 0.5 * np.cos(np.pi * i / max(frames - 1, 1))       # eased 0→1
        amp = float(strength * p)
        if move in ("dolly_in", "zoom_in"):
            scale = 1 + 0.10 * amp * (0.35 + d)                       # near pixels grow faster
            mx, my = cx + (xs - cx) / scale, cy + (ys - cy) / scale
        elif move in ("dolly_out", "zoom_out"):
            scale = 1 + 0.10 * (strength - amp) * (0.35 + d)
            mx, my = cx + (xs - cx) / scale, cy + (ys - cy) / scale
        elif move in ("orbit", "pan", "tracking"):
            shift = (amp - strength / 2) * 0.06 * w * (d - 0.5)        # parallax around mid-depth
            mx, my = xs - shift, ys
        else:  # tilt / crane
            shift = (amp - strength / 2) * 0.05 * h * (d - 0.5)
            mx, my = xs, ys - shift
        out.append(cv2.remap(image, mx.astype(np.float32), my.astype(np.float32), cv2.INTER_CUBIC,
                             borderMode=cv2.BORDER_REPLICATE))
    return out


# ── Optical flow + frame interpolation (OpenCV DIS) ──────────────────────────

_dis = None


def flow(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    global _dis
    if _dis is None:
        _dis = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
    ga, gb = cv2.cvtColor(a, cv2.COLOR_BGR2GRAY), cv2.cvtColor(b, cv2.COLOR_BGR2GRAY)
    return _dis.calc(ga, gb, None)


def _warp(img: np.ndarray, fl: np.ndarray, t: float) -> np.ndarray:
    h, w = fl.shape[:2]
    xs, ys = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
    return cv2.remap(img, xs + fl[..., 0] * t, ys + fl[..., 1] * t, cv2.INTER_LINEAR,
                     borderMode=cv2.BORDER_REPLICATE)


def interpolate(frames: list[np.ndarray], factor: int) -> list[np.ndarray]:
    """Insert factor-1 frames between each pair using bidirectional flow warping.

    Where forward and backward flow disagree (occlusions) the blend falls back
    towards the nearer source frame instead of ghosting both.
    """
    if factor < 2:
        return list(frames)
    out: list[np.ndarray] = []
    for a, b in zip(frames, frames[1:]):
        f_ab, f_ba = flow(a, b), flow(b, a)
        # forward-backward consistency → confidence map
        back = _warp(f_ba, f_ab, 1.0)
        err = np.linalg.norm(f_ab + back, axis=2)
        conf = np.clip(1.0 - err / 3.0, 0.0, 1.0)[..., None]
        out.append(a)
        for k in range(1, factor):
            t = k / factor
            wa = _warp(a, f_ba, t)           # a moved forward to time t
            wb = _warp(b, f_ab, 1 - t)       # b moved back to time t
            blend = (1 - t) * wa.astype(np.float32) + t * wb.astype(np.float32)
            near = (a if t < 0.5 else b).astype(np.float32)
            out.append(np.clip(conf * blend + (1 - conf) * near, 0, 255).astype(np.uint8))
    out.append(frames[-1])
    return out


# ── Super-resolution (Real-ESRGAN x2, BSD-3) ─────────────────────────────────

class Upscaler:
    def __init__(self):
        import torch
        from huggingface_hub import hf_hub_download
        from app.native_video.rrdbnet import load
        card = registry.get("real_esrgan_x2")
        require(ram_gb=card.min_ram_gb)
        path = hf_hub_download(card.repo, card.files[0], cache_dir=_hub_cache())
        self.torch = torch
        torch.set_num_threads(max(1, os.cpu_count() or 1))
        self.scale = 2
        self.model = load(path, scale=2).to(torch.bfloat16)

    def __call__(self, bgr: np.ndarray, tile: int = 256) -> np.ndarray:
        """Tiled so memory stays flat regardless of frame size."""
        torch = self.torch
        h, w = bgr.shape[:2]
        s = self.scale
        out = np.zeros((h * s, w * s, 3), np.uint8)
        pad = 12
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        for y in range(0, h, tile):
            for x in range(0, w, tile):
                y0, x0 = max(y - pad, 0), max(x - pad, 0)
                y1, x1 = min(y + tile + pad, h), min(x + tile + pad, w)
                t = torch.from_numpy(rgb[y0:y1, x0:x1]).permute(2, 0, 1).to(torch.bfloat16).div(255)[None]
                ph, pw = (y1 - y0) % 2, (x1 - x0) % 2          # pixel_unshuffle needs even sizes
                if ph or pw:
                    t = torch.nn.functional.pad(t, (0, pw, 0, ph), mode="replicate")
                with torch.no_grad():
                    r = self.model(t)[0].float().clamp(0, 1).permute(1, 2, 0).mul(255).round().byte().numpy()
                yy, xx = (y - y0) * s, (x - x0) * s
                hh, ww = min(tile, h - y) * s, min(tile, w - x) * s
                out[y * s:y * s + hh, x * s:x * s + ww] = r[yy:yy + hh, xx:xx + ww]
        return cv2.cvtColor(out, cv2.COLOR_RGB2BGR)


# ── Motion tracking (OpenCV) ─────────────────────────────────────────────────

def track_points(frames: list[np.ndarray], max_points: int = 60) -> dict:
    """Lucas-Kanade feature tracking: how many features survive, and their mean drift per frame."""
    g0 = cv2.cvtColor(frames[0], cv2.COLOR_BGR2GRAY)
    pts = cv2.goodFeaturesToTrack(g0, max_points, 0.01, 8)
    if pts is None:
        return {"tracked": 0, "survival": 0.0, "mean_drift_px": 0.0}
    start = len(pts)
    drift = []
    prev = g0
    for fr in frames[1:]:
        g = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)
        nxt, st, _ = cv2.calcOpticalFlowPyrLK(prev, g, pts, None)
        ok = st.reshape(-1) == 1
        if ok.any():
            drift.append(float(np.linalg.norm((nxt - pts)[ok], axis=2).mean()))
        pts, prev = nxt[ok].reshape(-1, 1, 2), g
        if len(pts) == 0:
            break
    return {"tracked": start, "survival": round(len(pts) / start, 3),
            "mean_drift_px": round(float(np.mean(drift)) if drift else 0.0, 3)}


def timed(fn, *a, **k):
    t = time.time()
    r = fn(*a, **k)
    return r, round(time.time() - t, 2)
