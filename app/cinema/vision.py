"""Visual intelligence: measure what is in frames instead of trusting prompts.

Lighting, composition, sharpness, depth layout, motion, temporal continuity
and character consistency, all computed from pixels with NumPy (and OpenCV
when present). Used by the quality engine and shown in the studio.
"""
from __future__ import annotations

from typing import Any

import numpy as np
from PIL import Image

from app.cinema.motion import _cv2, estimate_depth, optical_flow


def _gray(frame: np.ndarray) -> np.ndarray:
    return (0.299 * frame[..., 0] + 0.587 * frame[..., 1] + 0.114 * frame[..., 2]).astype(np.float32)


def sharpness(frame: np.ndarray) -> float:
    g = _gray(frame)
    lap = g[1:-1, 1:-1] * 4 - g[:-2, 1:-1] - g[2:, 1:-1] - g[1:-1, :-2] - g[1:-1, 2:]
    return float(lap.var())


def lighting(frame: np.ndarray) -> dict[str, Any]:
    g = _gray(frame)
    gx = float(np.mean(g[:, g.shape[1] // 2:]) - np.mean(g[:, : g.shape[1] // 2]))
    gy = float(np.mean(g[: g.shape[0] // 2]) - np.mean(g[g.shape[0] // 2:]))
    if max(abs(gx), abs(gy)) < 4:
        direction = "even"
    elif abs(gx) >= abs(gy):
        direction = "from right" if gx > 0 else "from left"
    else:
        direction = "from above" if gy > 0 else "from below"
    r, gch, b = (frame[..., i].astype(np.float32) for i in range(3))
    return {
        "brightness": round(float(g.mean()) / 255, 3),
        "contrast": round(float(g.std()) / 128, 3),
        "warmth": round(float((r.mean() - b.mean()) / 255), 3),
        "key_light": direction,
        "shadow_ratio": round(float((g < 40).mean()), 3),
        "highlight_ratio": round(float((g > 235).mean()), 3),
    }


def composition(frame: np.ndarray) -> dict[str, Any]:
    """Visual weight centroid from edge energy, compared with the thirds grid."""
    g = _gray(frame)
    ex = np.abs(np.diff(g, axis=1))[:-1, :]
    ey = np.abs(np.diff(g, axis=0))[:, :-1]
    e = ex + ey
    total = e.sum() or 1.0
    ys, xs = np.mgrid[0: e.shape[0], 0: e.shape[1]]
    cx, cy = float((e * xs).sum() / total / e.shape[1]), float((e * ys).sum() / total / e.shape[0])
    thirds = [(a, b) for a in (1 / 3, 2 / 3) for b in (1 / 3, 2 / 3)]
    dist = min(((cx - a) ** 2 + (cy - b) ** 2) ** 0.5 for a, b in thirds)
    centre = ((cx - 0.5) ** 2 + (cy - 0.5) ** 2) ** 0.5
    return {"subject_x": round(cx, 3), "subject_y": round(cy, 3),
            "thirds_distance": round(dist, 3),
            "layout": "centred" if centre < 0.08 else ("rule of thirds" if dist < 0.12 else "off-balance")}


def depth_layout(frame: np.ndarray) -> dict[str, Any]:
    depth, method = estimate_depth(Image.fromarray(frame))
    return {"method": method, "near_ratio": round(float((depth > 0.66).mean()), 3),
            "far_ratio": round(float((depth < 0.33).mean()), 3),
            "depth_range": round(float(depth.max() - depth.min()), 3)}


def colour_signature(image: np.ndarray) -> np.ndarray:
    """Normalised histogram of non-background pixels: hue and saturation, and brightness for greys and whites."""
    rgb = image[..., :3].astype(np.float32) / 255
    if image.shape[-1] == 4:
        mask = image[..., 3] > 128
    else:
        mask = np.ones(rgb.shape[:2], bool)
    mx, mn = rgb.max(-1), rgb.min(-1)
    sat = np.where(mx > 0, (mx - mn) / np.maximum(mx, 1e-6), 0)
    d = np.maximum(mx - mn, 1e-6)
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    hue = np.where(mx == r, ((g - b) / d) % 6, np.where(mx == g, (b - r) / d + 2, (r - g) / d + 4)) / 6
    keep = mask & (sat > 0.15)
    hist, _, _ = np.histogram2d(hue[keep], sat[keep], bins=(18, 4), range=((0, 1), (0, 1)))
    greys, _ = np.histogram(mx[mask & (sat <= 0.15)], bins=4, range=(0, 1))   # a grey animal is mostly these
    hist = np.concatenate([hist.flatten(), greys])
    return hist / (hist.sum() or 1)


def signature_similarity(a: np.ndarray, b: np.ndarray) -> float:
    """Histogram intersection in [0, 1]."""
    return float(np.minimum(a, b).sum())


def temporal(frames: list[np.ndarray]) -> dict[str, Any]:
    """Continuity across frames: flicker, frozen spans and mean motion."""
    if len(frames) < 2:
        return {"frames": len(frames)}
    means = np.array([_gray(f).mean() for f in frames])
    diffs = [float(np.abs(a.astype(np.int16) - b.astype(np.int16)).mean()) for a, b in zip(frames, frames[1:])]
    flow_mag = []
    if _cv2() is not None:
        for a, b in list(zip(frames, frames[1:]))[:: max(1, len(frames) // 8)]:
            f = optical_flow(a, b)
            if f is not None:
                flow_mag.append(float(np.hypot(f[..., 0], f[..., 1]).mean()))
    return {
        "frames": len(frames),
        "flicker": round(float(np.abs(np.diff(means)).mean()), 3),
        "max_jump": round(max(diffs), 3),
        "frozen_ratio": round(float(np.mean([d < 0.05 for d in diffs])), 3),
        "mean_flow_px": round(float(np.mean(flow_mag)), 3) if flow_mag else None,
    }


def analyse_frame(frame: np.ndarray, *, with_depth: bool = False) -> dict[str, Any]:
    report = {
        "sharpness": round(sharpness(frame), 1),
        "lighting": lighting(frame),
        "composition": composition(frame),
        "black": bool(_gray(frame).mean() < 8),
    }
    if with_depth:
        report["depth"] = depth_layout(frame)
    return report


def spatial_relations(boxes: dict[str, tuple[float, float, float, float]]) -> list[str]:
    """Plain relations between named boxes (x0, y0, x1, y1 in frame fractions)."""
    names = list(boxes)
    rel = []
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            ax, bx = (boxes[a][0] + boxes[a][2]) / 2, (boxes[b][0] + boxes[b][2]) / 2
            ah, bh = boxes[a][3] - boxes[a][1], boxes[b][3] - boxes[b][1]
            rel.append(f"{a} is {'left' if ax < bx else 'right'} of {b}")
            if abs(ah - bh) > 0.1:
                rel.append(f"{a if ah > bh else b} is closer to camera")
    return rel
