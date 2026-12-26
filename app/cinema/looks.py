"""Drawing styles for Flow's own films.

``flat``    a 2D cartoon: outlines, plain colours and one hard shadow (the default)
``soft3d``  rounded, lit figures, like soft clay puppets
``story``   paper and washed colour, like a picture book
"""
from __future__ import annotations

from functools import lru_cache

import numpy as np
from PIL import Image

try:
    import cv2
except ImportError:                       # drawn flat when OpenCV is missing
    cv2 = None

LOOKS = ("flat", "story", "soft3d")
DEFAULT = "flat"
_LIGHT = np.array([-0.47, -0.62, 0.63], np.float32)


def default_for(mode: str) -> str:
    return DEFAULT


@lru_cache(maxsize=1)
def _felt() -> np.ndarray:
    grain = np.random.default_rng(7).normal(0, 1, (512, 512)).astype(np.float32)
    grain = cv2.GaussianBlur(grain, (0, 0), 0.7)
    return 1 + 0.014 * grain / grain.std()


def finish(img: Image.Image, size: tuple[int, int], line: tuple[int, ...], look: str) -> Image.Image:
    """Bring a large drawing to its final size; in ``soft3d`` every outlined part becomes a rounded, lit volume."""
    if cv2 is None:
        return img.resize(size, Image.LANCZOS)
    big = np.asarray(img)
    part = ((big[..., 3] > 128) & (np.abs(big[..., :3].astype(np.int16) - np.array(line[:3], np.int16)).max(axis=2) > 2)).astype(np.uint8) * 255
    if look != "soft3d":
        return _cel(big, part).resize(size, Image.LANCZOS)
    small = np.asarray(img.resize(size, Image.LANCZOS)).copy()
    part = (cv2.resize(part, size, interpolation=cv2.INTER_AREA) > 150).astype(np.uint8)
    w, h = size
    deep = max(2.0, h * 0.06)
    d = np.minimum(cv2.distanceTransform(part, cv2.DIST_L2, 3), deep) / deep
    z = cv2.GaussianBlur(np.sqrt(1 - (1 - d) ** 2) * deep, (0, 0), max(0.8, h * 0.008))
    gx, gy = cv2.Sobel(z, cv2.CV_32F, 1, 0, scale=0.125), cv2.Sobel(z, cv2.CV_32F, 0, 1, scale=0.125)
    lit = np.clip((-gx * _LIGHT[0] - gy * _LIGHT[1] + _LIGHT[2]) / np.sqrt(gx * gx + gy * gy + 1), 0, 1)
    shade = (0.58 + 0.68 * lit) * np.linspace(1.05, 0.92, h, dtype=np.float32)[:, None]
    felt = _felt()
    shade *= np.tile(felt, (h // 512 + 1, w // 512 + 1))[:h, :w]
    shine = (lit ** 16 * 20 * (part > 0))[..., None]
    small[..., :3] = np.clip(small[..., :3] * shade[..., None] + shine, 0, 255).astype(np.uint8)
    return Image.fromarray(small)


def _cel(big: np.ndarray, part: np.ndarray) -> Image.Image:
    """One hard-edged shadow on the lower right of every outlined part, as painted on a cartoon cel."""
    h, w = part.shape
    dx, dy = max(2, int(h * 0.016)), max(2, int(h * 0.013))
    solid = cv2.morphologyEx(part, cv2.MORPH_OPEN, np.ones((max(3, h // 90),) * 2, np.uint8))      # thin lines take no shadow
    ahead = np.zeros_like(solid)
    ahead[:h - dy, :w - dx] = solid[dy:, dx:]
    out = big.copy()
    dark = (solid > 0) & (ahead == 0)
    out[dark, :3] = (out[dark, :3] * np.array([0.8, 0.78, 0.86])).astype(np.uint8)
    return Image.fromarray(out)


@lru_cache(maxsize=2)
def _paper(size: tuple[int, int]) -> np.ndarray:
    w, h = size
    rnd = np.random.default_rng(11)
    grain = cv2.GaussianBlur(rnd.normal(0, 1, (h, w)).astype(np.float32), (0, 0), 0.9)
    wash = cv2.resize(cv2.GaussianBlur(rnd.normal(0, 1, (h // 16 + 1, w // 16 + 1)).astype(np.float32), (0, 0), 2.2), (w, h), interpolation=cv2.INTER_CUBIC)
    yy, xx = np.mgrid[-1:1:h * 1j, -1:1:w * 1j]
    edge = np.clip(np.maximum(np.abs(xx), np.abs(yy)) - 0.86, 0, 1) * 1.1        # the page shows at its border
    tone = np.clip(0.93 + 0.022 * grain / grain.std() + 0.018 * wash / wash.std(), 0.72, 1) - edge * 0.25
    return (tone[..., None] * np.array([255, 251, 240])).clip(0, 255).astype(np.uint8)


def page(frame: np.ndarray, look: str) -> np.ndarray:
    """The finished frame on its material: only the picture book has one."""
    if look != "story" or cv2 is None:
        return frame
    paper = _paper((frame.shape[1], frame.shape[0]))
    return cv2.multiply(cv2.addWeighted(frame, 0.86, paper, 0.14, 6), paper, scale=1 / 255)
