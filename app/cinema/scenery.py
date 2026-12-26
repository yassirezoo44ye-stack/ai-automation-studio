"""A drawn background that lives: wind in the trees and grass, drifting clouds,
running water, birds, falling leaves, fireflies and twinkling stars.

The painter leaves notes about what it drew (``Notes``). ``Scenery`` uses them
to draw the moving things on the picture and to bend the picture itself.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

STEP = 8            # the wind is worked out on a grid this many times smaller


@dataclass
class Notes:
    kind: str
    lighting: str
    horizon: float
    sky: Image.Image | None = None                                     # L mask of open sky
    trees: list[tuple[float, float, float]] = field(default_factory=list)   # x, ground y, height
    stars: list[tuple[float, float]] = field(default_factory=list)
    elements: list[dict] = field(default_factory=list)
    push: bool = False
    crisp: bool = False                                                # 2D: hard-edged clouds
    surface: tuple[float, float] | None = None                          # water, from y to y
    mill: tuple[float, float, float] | None = None                      # hub x, hub y, blade length
    strings: list[tuple[tuple[float, float], tuple[float, float]]] = field(default_factory=list)    # lanterns hang here
    smoke: list[tuple[float, float]] = field(default_factory=list)


class Scenery:
    def __init__(self, bg: np.ndarray, notes: Notes, seed: int):
        self.notes, self.bg = notes, bg
        self.H, self.W = H, W = bg.shape[:2]
        rnd = random.Random(seed ^ 0x5EED)
        self.night = notes.lighting in ("night", "dusk")
        gh, gw = H // STEP + 1, W // STEP + 1
        gy, gx = np.mgrid[0:gh, 0:gw].astype(np.float32) * STEP
        self.gx = gx
        self.wind = np.zeros((gh, gw), np.float32)
        for x, ground, tall in notes.trees:
            high = (ground - gy) / tall
            up = np.clip(high, 0, 1.1) ** 1.4 * np.clip((1.4 - high) / 0.25, 0, 1)      # the sky above stays still
            side = np.clip(1.6 - np.abs(gx - x) / (tall * 0.45), 0, 1)
            self.wind = np.maximum(self.wind, up * side * (gy < ground))
        self.water = np.zeros((gh, gw), np.float32)
        self.surface: tuple[float, float] | None = notes.surface
        kinds = {e["kind"]: e for e in notes.elements}
        if notes.kind == "sea":
            self.surface = (notes.horizon + (H - notes.horizon) * 0.27, H * 0.775)
        elif "river" in kinds:
            self.surface = (H * 0.715, H * 0.775)
        if self.surface:
            a, b = self.surface
            self.water = np.clip(np.minimum(gy - a, b - gy) / (H * 0.02), 0, 1)
        self.float = self.shake = None
        self.boat: float | None = kinds["boat"]["x"] * W if "boat" in kinds else None
        if "boat" in kinds:
            e = kinds["boat"]
            x, y = e["x"] * W, notes.horizon + H * 0.06
            self.float = np.clip(1.6 - np.abs(gx - x) / (W * 0.08), 0, 1) * np.clip(1.6 - np.abs(gy - y) / (H * 0.08), 0, 1)
        if notes.push and "rock" in kinds:
            x = kinds["rock"]["x"] * W
            self.shake = np.clip(1.5 - np.abs(gx - x) / (W * 0.1), 0, 1) * np.clip((H * 0.8 - gy) / (H * 0.12), 0, 1) * (gy > H * 0.5)
        sky = notes.horizon
        self.mask = np.asarray(notes.sky) if notes.sky is not None else None
        self.clouds = []
        if notes.kind != "studio" and self.mask is not None:
            tint = {"day": (255, 255, 255), "golden": (255, 226, 186), "dawn": (240, 190, 170),
                    "dusk": (150, 104, 140)}.get(notes.lighting, (52, 62, 96))
            for k in range(5):
                w = int(W * rnd.uniform(0.14, 0.26))
                self.clouds.append((self._cloud(w, rnd, notes.crisp), np.array(tint, np.float32), W * (k + rnd.random() * 0.6) / 4.2,
                                    int(sky * rnd.uniform(0.04, 0.42)), W * rnd.uniform(0.008, 0.018)))
        self.birds = [(rnd.random() * W, sky * rnd.uniform(0.16, 0.42), W * rnd.uniform(0.035, 0.055), rnd.uniform(0, 6), H * rnd.uniform(0.010, 0.016))
                      for _ in range(4)] if not self.night and notes.kind not in ("studio", "city") else []
        self.glints = [(rnd.random() * W, rnd.random(), rnd.uniform(0.02, 0.05) * W, rnd.uniform(0.7, 1.3)) for _ in range(34)] if self.surface else []
        forest = notes.kind in ("forest", "mountains", "farm") and "stage" not in kinds
        self.flakes = [(rnd.random() * W, rnd.random(), rnd.uniform(0.05, 0.12), rnd.uniform(0.0018, 0.0045) * H, rnd.uniform(0, 6)) for _ in range(130)] if notes.kind == "snow" else []
        self.grass = [(rnd.random() * W, H * rnd.uniform(0.8, 0.93), H * rnd.uniform(0.016, 0.034), rnd.randint(0, 9)) for _ in range(90)] if forest else []
        self.leaves = [(rnd.random() * W, rnd.random(), rnd.uniform(0.05, 0.1), rnd.uniform(0, 6)) for _ in range(9)] if forest and not self.night else []
        self.flies = [(rnd.random() * W, H * rnd.uniform(0.45, 0.85), rnd.uniform(0, 6), rnd.uniform(0.5, 1.1)) for _ in range(22)] if forest and self.night else []
        self.sand = [(rnd.random() * W, H * rnd.uniform(0.68, 0.92), rnd.uniform(0.05, 0.12) * W) for _ in range(16)] if notes.kind in ("desert", "oasis") else []
        base = bg[int(H * 0.86), W // 2].astype(int) if forest else (0, 0, 0)
        self.blade = tuple(int(min(255, c * 1.35 + 14)) for c in base)

    @staticmethod
    def _cloud(w: int, rnd: random.Random, crisp: bool) -> np.ndarray:
        h = int(w * 0.36)
        img = Image.new("L", (w, int(h * 1.12)), 0)
        d = ImageDraw.Draw(img)
        d.rounded_rectangle([w * 0.1, h * 0.58, w * 0.9, h * 0.84], radius=int(h * 0.13), fill=205)
        for k in range(5):
            cx, r = w * (0.22 + 0.14 * k), h * rnd.uniform(0.2, 0.36) * (1.15 if k in (1, 2, 3) else 0.8)
            d.ellipse([cx - r, h * 0.6 - r, cx + r, min(h * 0.86, h * 0.6 + r)], fill=205)
        return (np.asarray(img.filter(ImageFilter.GaussianBlur(1 if crisp else max(1, w // 90)))).astype(np.float32) / 255)[..., None]

    def bend(self, t: float) -> tuple[np.ndarray, np.ndarray]:
        """How far the picture moves at each grid point: (dx, dy) in pixels."""
        W, H = self.W, self.H
        gust = 0.55 * math.sin(t * 0.7) + 0.45 * math.sin(t * 0.31 + 1)
        dx = self.wind * H * 0.013 * (np.sin(t * 1.9 + self.gx * (9 / W)) + 0.45 * np.sin(t * 3.7 + self.gx * (31 / W)) + 0.8 * gust)
        dy = np.zeros_like(dx)
        if self.surface:
            dy += self.water * H * 0.004 * np.sin(t * 2.4 + self.gx * (55 / W))
            dx += self.water * W * 0.003 * np.sin(t * 1.5 + self.gx * (23 / W))
        if self.float is not None:
            dy += self.float * H * 0.009 * math.sin(t * 1.6)
        if self.shake is not None:
            dx += self.shake * H * 0.005 * math.sin(t * 9) * max(0.0, math.sin(t * 2.4))
        return dx.astype(np.float32), dy.astype(np.float32)

    def paint(self, t: float) -> np.ndarray:
        """The background at time ``t``, with everything that moves on it."""
        W, H = self.W, self.H
        frame = self.bg.copy()
        for alpha, tint, x0, y, speed in self.clouds:
            h, w = alpha.shape[:2]
            x = int((x0 + speed * t) % (W + w)) - w
            a, b = max(0, x), min(W, x + w)
            if b > a:
                part = frame[y:y + h, a:b]
                m = alpha[:part.shape[0], a - x:b - x] * (self.mask[y:y + h, a:b, None] > 0) * (0.5 if self.night else 0.85)
                part[:] = (part + (tint - part) * m).astype(np.uint8)
        for k, (x, y) in enumerate(self.notes.stars[::3]):
            if math.sin(t * 2.1 + k * 1.7) > 0.55 and self.mask is not None and self.mask[int(y), int(x)]:
                frame[int(y):int(y) + 2, int(x):int(x) + 2] = 255
        img = Image.fromarray(frame)
        d = ImageDraw.Draw(img, "RGBA")
        thin = max(2, H // 420)
        for x0, y0, speed, ph, size in self.birds:
            x = (x0 + speed * t) % (W * 1.1) - W * 0.05
            y = y0 + H * 0.012 * math.sin(t * 0.8 + ph)
            flap = math.sin(t * 8 + ph) if math.sin(t * 0.9 + ph) > -0.4 else 0.25      # flap, then glide
            d.line([(x - size * 1.5, y - size * flap), (x - size * 0.6, y - size * 0.35 * flap - size * 0.2), (x, y),
                    (x + size * 0.6, y - size * 0.35 * flap - size * 0.2), (x + size * 1.5, y - size * flap)], fill=(48, 48, 62, 230), width=thin + 1, joint="curve")
        if self.notes.mill:
            mx, my, reach = self.notes.mill
            sail, frame_ = ((104, 104, 136), (74, 70, 96)) if self.night else ((250, 246, 236), (150, 112, 84))
            for k in range(4):
                a = t * 0.55 + k * math.pi / 2
                ux, uy = math.cos(a), math.sin(a)
                d.polygon([(mx + ux * reach * f - uy * reach * s, my + uy * reach * f + ux * reach * s) for f, s in ((0.16, 0), (1, 0), (1, 0.17), (0.16, 0.13))],
                          fill=sail + (240,), outline=frame_ + (255,))
                d.line([mx, my, mx + ux * reach, my + uy * reach], fill=frame_ + (255,), width=thin + 2)
            d.ellipse([mx - reach * 0.06, my - reach * 0.06, mx + reach * 0.06, my + reach * 0.06], fill=frame_ + (255,))
        for (ax, ay), (bx, by) in self.notes.strings:
            wire = [(W * (ax + (bx - ax) * f), H * (ay + (by - ay) * f + 0.055 * math.sin(math.pi * f)) + H * 0.003 * math.sin(t * 1.3 + f * 5)) for f in (k / 12 for k in range(13))]
            d.line(wire, fill=(70, 50, 46, 255), width=thin)
            for k in range(1, 12, 2):
                x, y = wire[k]
                x += H * 0.006 * math.sin(t * 1.7 + k)
                r, colour = H * 0.014, ((255, 206, 104), (238, 112, 84), (92, 190, 186))[k // 2 % 3]
                if self.night:
                    glow = int(40 + 14 * math.sin(t * 5 + k * 2))
                    d.ellipse([x - r * 3.4, y - r * 2.2, x + r * 3.4, y + r * 4.6], fill=colour + (glow,))
                d.polygon([(x, y), (x + r * 0.8, y + r * 0.8), (x + r * 0.5, y + r * 2.3), (x - r * 0.5, y + r * 2.3), (x - r * 0.8, y + r * 0.8)], fill=colour + (255,), outline=(90, 60, 44, 255))
        for sx, sy in self.notes.smoke:
            for k in range(6):
                f = (t * 0.16 + k / 6) % 1
                x, y, r = sx + W * 0.03 * f + W * 0.004 * math.sin(t + k * 2), sy - H * 0.13 * f, H * (0.008 + 0.022 * f)
                d.ellipse([x - r, y - r, x + r, y + r], fill=(236, 238, 246, int(120 * (1 - f))))
        for x0, start, speed, r, ph in self.flakes:
            f = (start + speed * t) % 1
            x, y = (x0 + W * 0.02 * math.sin(t * 0.9 + ph)) % W, H * f
            d.ellipse([x - r, y - r, x + r, y + r], fill=(255, 255, 255, 225))
        if self.surface:
            top, bottom = self.surface
            for x0, depth, length, speed in self.glints:
                x = (x0 + t * W * 0.035 * speed) % (W + length) - length
                y = top + (bottom - top) * depth
                if self.boat is not None and abs(x + length / 2 - self.boat) < W * 0.08 and depth < 0.6:
                    continue
                glow = int(70 + 80 * (0.5 + 0.5 * math.sin(t * 2.3 * speed + x0)))
                d.line([x, y, x + length, y], fill=(214, 236, 255, glow), width=thin)
        for x0, y, length in self.sand:
            x = (x0 + t * W * 0.07) % (W * 1.2) - W * 0.1
            d.line([x, y, x + length, y - H * 0.004], fill=(255, 236, 200, 46), width=thin)
        for x, y, tall, tone in self.grass:
            sway = tall * (0.32 * math.sin(t * 2.2 + x * 9 / W) + 0.14 * math.sin(t * 4.1 + tone))
            for side in (-0.35, 0.05, 0.42):
                d.line([(x + tall * side * 0.4, y), (x + tall * side + sway, y - tall * (1 - abs(side) * 0.5))], fill=self.blade + (225,), width=thin)
            if tone == 0 and not self.night:
                fx, fy, r = x + sway, y - tall * 1.05, H * 0.0055
                d.ellipse([fx - r, fy - r, fx + r, fy + r], fill=(250, 214, 90, 255) if int(x) % 2 else (240, 130, 150, 255))
        for x0, start, speed, ph in self.leaves:
            f = (start + speed * t) % 1.0
            x, y, r = (x0 + W * 0.05 * math.sin(t * 1.4 + ph) + W * 0.03 * t * speed * 8) % W, H * (0.3 + 0.58 * f), H * 0.006
            turn = math.sin(t * 3 + ph)
            d.ellipse([x - r * 1.5, y - r * max(0.3, abs(turn)), x + r * 1.5, y + r * max(0.3, abs(turn))], fill=(214, 160, 62, 235))
        for x0, y0, ph, speed in self.flies:
            glow = max(0.0, math.sin(t * 1.6 * speed + ph))
            if glow > 0.05:
                x, y, r = x0 + W * 0.02 * math.sin(t * 0.7 * speed + ph), y0 + H * 0.025 * math.sin(t * 0.9 * speed + ph * 2), H * 0.0035
                d.ellipse([x - r * 3, y - r * 3, x + r * 3, y + r * 3], fill=(240, 240, 130, int(60 * glow)))
                d.ellipse([x - r, y - r, x + r, y + r], fill=(255, 252, 190, int(255 * glow)))
        return np.asarray(img)
