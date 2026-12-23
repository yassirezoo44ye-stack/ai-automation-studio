"""Visual Intelligence: measurable facts about frames and clips.

Covers sharpness, exposure, colour/light, composition, depth layering, motion
(magnitude, direction, consistency), temporal stability (flicker, flow-warp
error), tracking, and prompt alignment (CLIP). Each number has a stated
meaning so the Quality Engine can gate on it and a person can read it.
"""
from __future__ import annotations

import math

import cv2
import numpy as np

from app.native_video import vision


def frame_facts(bgr: np.ndarray) -> dict:
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    b, g, r = (float(c.mean()) for c in cv2.split(bgr))
    lum = gray.astype(np.float32) / 255
    # Composition: centre of visual mass (gradient energy) relative to the frame.
    gx, gy = cv2.Sobel(gray, cv2.CV_32F, 1, 0), cv2.Sobel(gray, cv2.CV_32F, 0, 1)
    energy = cv2.GaussianBlur(np.hypot(gx, gy), (0, 0), 9)
    ys, xs = np.indices(energy.shape)
    tot = float(energy.sum()) or 1.0
    cx, cy = float((energy * xs).sum() / tot / gray.shape[1]), float((energy * ys).sum() / tot / gray.shape[0])
    thirds = min(math.hypot(cx - tx, cy - ty) for tx in (1 / 3, 2 / 3) for ty in (1 / 3, 2 / 3))
    return {
        "sharpness": round(float(cv2.Laplacian(gray, cv2.CV_64F).var()), 1),   # higher = crisper
        "brightness": round(float(lum.mean()), 3),
        "contrast": round(float(lum.std()), 3),
        "clipped_dark": round(float((gray < 5).mean()), 4),
        "clipped_bright": round(float((gray > 250).mean()), 4),
        "warmth": round((r - b) / 255, 3),                                    # >0 warm, <0 cool light
        "colourfulness": round(float(np.hypot(lab[..., 1].std(), lab[..., 2].std())), 2),
        "subject_centre": [round(cx, 3), round(cy, 3)],
        "thirds_distance": round(thirds, 3),                                  # 0 = on a thirds point
    }


def clip_facts(frames: list[np.ndarray], *, depth: np.ndarray | None = None) -> dict:
    """Temporal facts over a clip (frames at their native rate)."""
    lum = [float(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY).mean()) for f in frames]
    diffs = np.abs(np.diff(lum)) if len(lum) > 1 else np.array([0.0])
    mags, dirs, warp_err = [], [], []
    for a, b in zip(frames, frames[1:]):
        fl = vision.flow(a, b)
        mag = np.linalg.norm(fl, axis=2)
        mags.append(float(mag.mean()))
        dirs.append(math.degrees(math.atan2(float(fl[..., 1].mean()), float(fl[..., 0].mean()))))
        # Temporal consistency: warp b back onto a with the flow; residual = what flow can't explain.
        h, w = mag.shape
        xs, ys = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
        back = cv2.remap(b, xs + fl[..., 0], ys + fl[..., 1], cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        warp_err.append(float(np.abs(back.astype(np.int16) - a.astype(np.int16)).mean()))
    out = {
        "frames": len(frames),
        "flicker": round(float(diffs.std()), 3),                    # luminance jitter frame-to-frame
        "mean_motion_px": round(float(np.mean(mags)) if mags else 0.0, 3),
        "motion_direction_deg": round(float(np.median(dirs)) if dirs else 0.0, 1),
        "warp_error": round(float(np.mean(warp_err)) if warp_err else 0.0, 2),   # lower = steadier
        "tracking": vision.track_points(frames) if len(frames) > 1 else None,
        "first_frame": frame_facts(frames[0]),
    }
    if depth is not None:
        near, far = float((depth > 0.66).mean()), float((depth < 0.33).mean())
        out["depth_layers"] = {"near": round(near, 3), "mid": round(1 - near - far, 3), "far": round(far, 3)}
    return out


class PromptAlignment:
    """CLIP cosine similarity between frames and the prompt (0.25–0.35 is typical for on-topic images)."""

    def __init__(self):
        import torch
        from transformers import CLIPModel, CLIPProcessor
        from app.native_video import registry
        from app.native_video.resources import models_dir_root, require
        import os
        card = registry.get("clip_vit_b32")
        require(ram_gb=card.min_ram_gb)
        cache = os.path.join(models_dir_root(), "hub")
        self.torch = torch
        self.model = CLIPModel.from_pretrained(card.repo, cache_dir=cache).eval()
        self.proc = CLIPProcessor.from_pretrained(card.repo, cache_dir=cache)

    def __call__(self, frames: list[np.ndarray], prompt: str, samples: int = 4) -> float:
        idx = np.linspace(0, len(frames) - 1, min(samples, len(frames))).astype(int)
        imgs = [cv2.cvtColor(frames[i], cv2.COLOR_BGR2RGB) for i in idx]
        inp = self.proc(text=[prompt], images=imgs, return_tensors="pt", padding=True, truncation=True)
        with self.torch.no_grad():
            out = self.model(**inp)
        img = out.image_embeds / out.image_embeds.norm(dim=-1, keepdim=True)
        txt = out.text_embeds / out.text_embeds.norm(dim=-1, keepdim=True)
        return round(float((img @ txt.T).mean()), 4)
