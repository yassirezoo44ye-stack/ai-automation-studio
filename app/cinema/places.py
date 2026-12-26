"""Places Flow can draw: mountain valley, old Gulf quarter, farm, oasis, snowy village, forest."""
from __future__ import annotations

import math
import random
import re
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

RGB = tuple[int, int, int]
PLACES = ("forest", "mountains", "oldtown", "farm", "oasis", "snow", "sea", "desert", "city")
_WORDS = (
    ("snow", r"snow|ثلج|ثلوج|ثلجي"),
    ("oldtown", r"old (?:town|quarter)|souq|alley|الحي القديم|حارة|الحارة|سكة|السوق القديم"),
    ("oasis", r"oasis|واحة"),
    ("farm", r"\bfarm|\bbarn|مزرعة|حظيرة|مسرح"),
    ("mountains", r"mountain|valley|جبل|جبال|الوادي|وادٍ"),
    ("forest", r"forest|jungle|meadow|غابة|الغابة|مرج|بستان"),
)


def kind_of(text: str) -> str | None:
    return next((kind for kind, words in _WORDS if re.search(words, text, re.I)), None)


def _mix(a: RGB, b: RGB, t: float) -> RGB:
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))  # type: ignore[return-value]


_TINT: dict[str, tuple[RGB, float]] = {
    "night": ((14, 24, 62), 0.62), "dusk": ((86, 44, 92), 0.38), "golden": ((255, 160, 70), 0.2), "dawn": ((150, 96, 104), 0.24)}


class _Canvas:
    """Draws at twice the size: plain 2D colours, or (``soft``) lit from the upper left."""

    def __init__(self, bg: Image.Image, light: str, soft: bool):
        self.soft = soft
        self.W, self.H = bg.size
        self.img = bg.resize((self.W * 2, self.H * 2), Image.BILINEAR)
        self.d = ImageDraw.Draw(self.img, "RGBA")
        self.light = light

    def tint(self, c: RGB) -> RGB:
        over, amount = _TINT.get(self.light, ((0, 0, 0), 0.0))
        return _mix(c, over, amount)

    def p(self, pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
        return [(x * 2, y * 2) for x, y in pts]

    def poly(self, pts: list[tuple[float, float]], top: RGB, bottom: RGB | None = None) -> None:
        """A shape filled from one colour down to another."""
        if bottom is not None and not self.soft:
            top, bottom = _mix(top, bottom, 0.4), None
        top, pts = self.tint(top), self.p(pts)
        if bottom is None:
            self.d.polygon(pts, fill=top + (255,))
            return
        bottom = self.tint(bottom)
        x0, y0 = int(max(0, min(x for x, _ in pts))), int(max(0, min(y for _, y in pts)))
        x1, y1 = int(min(self.W * 2, max(x for x, _ in pts))) + 1, int(min(self.H * 2, max(y for _, y in pts))) + 1
        if x1 <= x0 or y1 <= y0:
            return
        mask = Image.new("L", (x1 - x0, y1 - y0), 0)
        ImageDraw.Draw(mask).polygon([(x - x0, y - y0) for x, y in pts], fill=255)
        ramp = np.linspace(0, 1, y1 - y0)[:, None, None]
        fill = np.repeat((np.array(top) * (1 - ramp) + np.array(bottom) * ramp).astype(np.uint8), x1 - x0, axis=1)
        self.img.paste(Image.fromarray(fill), (x0, y0), mask)

    def box(self, x0: float, y0: float, x1: float, y1: float, top: RGB, bottom: RGB | None = None) -> None:
        self.poly([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], top, bottom)

    def ball(self, x: float, y: float, r: float, c: RGB, flat: float = 1.0) -> None:
        if not self.soft:
            for s, q, tone in ((1.0, 0.0, _mix(c, (10, 24, 44), 0.26)), (0.88, 0.1, c)):
                self.d.ellipse([(x - q * r - s * r) * 2, (y - (q + s) * r * flat) * 2, (x - q * r + s * r) * 2, (y - (q - s) * r * flat) * 2],
                               fill=self.tint(tone) + (255,))
            return
        dark, bright = self.tint(_mix(c, (10, 24, 34), 0.34)), self.tint(_mix(c, (255, 246, 190), 0.3))
        for k in range(12):
            t = k / 11
            s, q = r * (1 - 0.72 * t), r * 0.3 * t
            self.d.ellipse([(x - q - s) * 2, (y - (q * 1.15 + s) * flat) * 2, (x - q + s) * 2, (y - (q * 1.15 - s) * flat) * 2],
                           fill=_mix(dark, bright, t ** 0.8) + (255,))

    def hill(self, y: float, amp: float, waves: float, phase: float, top: RGB, bottom: RGB) -> None:
        W, H = self.W, self.H
        edge = [(W * k / 60, y - amp * math.sin(k / 60 * waves * math.pi + phase)) for k in range(61)]
        self.poly([*edge, (W, H), (0, H)], top, bottom)

    def done(self) -> Image.Image:
        return self.img.resize((self.W, self.H), Image.BOX)


def _tree(c: _Canvas, x: float, y: float, tall: float, green: RGB, notes: Any, rnd: random.Random) -> None:
    c.poly([(x - tall * 0.05, y), (x - tall * 0.03, y - tall * 0.5), (x + tall * 0.03, y - tall * 0.5), (x + tall * 0.05, y)], (124, 86, 56), (84, 56, 40))
    for ox, oy, r in ((-0.2, 0.52, 0.2), (0.2, 0.54, 0.2), (0.0, 0.5, 0.2), (-0.11, 0.72, 0.21), (0.13, 0.74, 0.2), (0.0, 0.86, 0.16)):
        c.ball(x + ox * tall, y - oy * tall, r * tall * rnd.uniform(0.94, 1.08), green)
    notes.trees.append((x, y, tall))


def _pine(c: _Canvas, x: float, y: float, tall: float, notes: Any, snow: bool = False) -> None:
    c.box(x - tall * 0.03, y - tall * 0.16, x + tall * 0.03, y, (104, 74, 52))
    for k in range(4):
        base, w = y - tall * (0.12 + 0.2 * k), tall * (0.25 - 0.048 * k)
        tip = base - tall * 0.34
        c.poly([(x - w, base), (x, tip), (x, base + w * 0.16)], (74, 134, 96), (44, 98, 76))
        c.poly([(x + w, base), (x, tip), (x, base + w * 0.16)], (44, 98, 76), (28, 70, 60))
        if snow:
            c.poly([(x - w * 0.55, base - tall * 0.13), (x, tip), (x + w * 0.5, base - tall * 0.14), (x + w * 0.2, base - tall * 0.1), (x - w * 0.1, base - tall * 0.15)],
                   (250, 253, 255), (214, 228, 244))
    notes.trees.append((x, y, tall))


def _palm(c: _Canvas, x: float, y: float, tall: float, notes: Any) -> None:
    for k in range(14):
        t = k / 14
        c.ball(x + tall * 0.1 * t * t, y - tall * 0.8 * t, tall * (0.045 - 0.016 * t), (150, 108, 70))
    tx, ty = x + tall * 0.1, y - tall * 0.8
    for a, length in ((-0.1, 0.36), (0.5, 0.4), (0.95, 0.34), (2.2, 0.34), (2.65, 0.4), (3.25, 0.36)):
        dx, dy = math.cos(a), -math.sin(a)
        mid = (tx + dx * length * tall * 0.55, ty + dy * length * tall * 0.55 - tall * 0.09)
        end = (tx + dx * length * tall, ty + dy * length * tall * 0.45 + tall * 0.1)
        green = (104, 168, 84) if dx < 0 else (62, 124, 74)
        c.poly([(tx, ty - tall * 0.02), mid, end, (mid[0], mid[1] + tall * 0.075), (tx, ty + tall * 0.03)], green, _mix(green, (20, 60, 50), 0.4))
    for ox in (-0.03, 0.02, 0.055):
        c.ball(tx + ox * tall, ty + tall * 0.05, tall * 0.026, (186, 104, 44))
    notes.trees.append((x + tall * 0.06, y, tall * 0.95))


def _house(c: _Canvas, x: float, ground: float, w: float, h: float, wall: RGB, rnd: random.Random, night: bool, tower: bool) -> None:
    c.box(x, ground - h, x + w, ground, _mix(wall, (255, 246, 222), 0.25), _mix(wall, (120, 84, 60), 0.25))
    c.box(x + w * 0.86, ground - h, x + w, ground, _mix(wall, (100, 70, 56), 0.35), _mix(wall, (80, 54, 46), 0.5))
    n = max(3, int(w / (c.W * 0.018)))
    for k in range(n):                                   # battlements
        a = x + w * (k + 0.18) / n
        c.poly([(a, ground - h), (a + w * 0.32 / n, ground - h - c.H * 0.016), (a + w * 0.64 / n, ground - h)], _mix(wall, (255, 246, 222), 0.25))
    if tower:                                            # barjeel, the wind tower
        tx, tw, th = x + w * 0.2, w * 0.42, h * 0.6
        top = ground - h - th
        c.box(tx, top, tx + tw, ground - h * 0.98, _mix(wall, (255, 240, 210), 0.32), wall)
        for k in range(3):
            a = tx + tw * (0.12 + 0.28 * k)
            c.box(a, top + th * 0.12, a + tw * 0.18, top + th * 0.72, (86, 58, 46), (120, 84, 62))
        c.box(tx - tw * 0.06, top - th * 0.05, tx + tw * 1.06, top + th * 0.03, _mix(wall, (90, 60, 44), 0.3))
        for k in range(4):
            c.box(tx + tw * (0.1 + 0.25 * k), top + th * 0.8, tx + tw * (0.13 + 0.25 * k), top + th * 0.86, (90, 62, 46))
    warm: RGB = (255, 206, 112) if night else (92, 70, 62)
    glow = c.light
    c.light = "day" if night else glow                    # lamps are not dimmed by the night
    for k in range(2):
        a, b = x + w * (0.12 + 0.46 * k), ground - h * 0.78
        c.box(a, b, a + w * 0.16, b + h * 0.2, warm, _mix(warm, (170, 90, 50), 0.35))
        c.box(a + w * 0.07, b, a + w * 0.09, b + h * 0.2, (84, 56, 42))
        c.box(a, b + h * 0.09, a + w * 0.16, b + h * 0.105, (84, 56, 42))
    c.light = glow
    door = x + w * rnd.uniform(0.3, 0.5)
    dw, dh = min(w * 0.24, c.W * 0.05), h * 0.42
    c.d.pieslice([door * 2, (ground - dh * 1.35) * 2, (door + dw) * 2, (ground - dh * 0.65) * 2], 180, 360, fill=c.tint((58, 112, 122)) + (255,))
    c.box(door, ground - dh, door + dw, ground, (58, 112, 122), (38, 78, 92))
    c.box(door + dw * 0.48, ground - dh, door + dw * 0.52, ground, (28, 56, 66))


def paint(bg: Image.Image, kind: str, light: str, notes: Any, seed: int, soft: bool = False) -> Image.Image:
    """Draw the place on a finished sky; ``notes`` learns what can move."""
    c, rnd = _Canvas(bg, light, soft), random.Random(seed)
    W, H = c.W, c.H
    hz, night = notes.horizon, light in ("night", "dusk")
    haze: RGB = (190, 208, 226)
    if kind == "mountains":
        for layer, (rock, peak, count) in enumerate((((150, 168, 196), 0.36, 5), ((112, 128, 152), 0.27, 6))):
            for k in range(count):
                x, tall, w = W * (k + rnd.uniform(0.25, 0.75)) / count, H * peak * rnd.uniform(0.75, 1.15), W * rnd.uniform(0.15, 0.2)
                top, foot, bend = hz - tall, hz + H * 0.04, w * rnd.uniform(-0.12, 0.12)
                c.poly([(x - w, foot), (x, top), (x + bend, foot)], _mix(rock, (255, 246, 230), 0.32), _mix(rock, haze, 0.4))
                c.poly([(x + w, foot), (x, top), (x + bend, foot)], _mix(rock, (40, 50, 90), 0.28), _mix(rock, haze, 0.25))
                s = tall * 0.3
                c.poly([(x, top), (x - w * 0.3, top + s), (x - w * 0.14, top + s * 0.82), (x - w * 0.04, top + s * 1.15), (x + bend * 0.3, top + s * 0.8)],
                       (255, 255, 255), (228, 238, 250))
                c.poly([(x, top), (x + w * 0.3, top + s), (x + w * 0.16, top + s * 0.8), (x + w * 0.08, top + s * 1.1), (x + bend * 0.3, top + s * 0.8)],
                       (216, 228, 246), (188, 204, 230))
        c.hill(hz + H * 0.02, H * 0.03, 3, rnd.random() * 6, (146, 190, 116), (86, 146, 84))
        for k in range(11):
            if abs(k / 10 - 0.5) > 0.14:
                _pine(c, W * (k + rnd.uniform(0.2, 0.8)) / 11, hz + H * rnd.uniform(0.035, 0.07), H * rnd.uniform(0.17, 0.27), notes)
        c.hill(hz + H * 0.105, H * 0.022, 4, rnd.random() * 6, (128, 182, 96), (62, 122, 70))
        for _ in range(12):
            x = W * rnd.random()
            c.ball(x, H * rnd.uniform(0.86, 0.95), W * rnd.uniform(0.006, 0.016), (150, 150, 158), 0.7)
    elif kind == "oldtown":
        for k in range(3):
            _palm(c, W * (0.16 + 0.34 * k + rnd.uniform(-0.04, 0.04)), hz + H * 0.02, H * rnd.uniform(0.38, 0.46), notes)
        x, k = -W * 0.02, 0
        while x < W:                                      # houses at the back, then nearer ones at the sides
            w = W * rnd.uniform(0.12, 0.17)
            _house(c, x, hz + H * 0.07, w, H * rnd.uniform(0.2, 0.28), rnd.choice(((222, 188, 142), (210, 170, 124), (232, 204, 164))), rnd, night, k % 3 == 1)
            x, k = x + w * 1.02, k + 1
        c.hill(hz + H * 0.07, 0, 1, 0, (226, 194, 148), (176, 132, 96))
        for row in range(6):                              # paving that widens towards the audience
            y = hz + H * (0.085 + 0.012 * row * (row + 2) * 0.55)
            for k in range(26 - 2 * row):
                a = W * ((k + 0.5 * (row % 2)) / (26 - 2 * row) + rnd.uniform(-0.003, 0.003))
                c.d.ellipse([a * 2, y * 2, (a + W * 0.026 * (1 + row * 0.1)) * 2, (y + H * 0.007 * (1 + row * 0.35)) * 2],
                            fill=c.tint(_mix((206, 170, 124), (170, 130, 96), rnd.random())) + (190,))
        notes.strings = [((0.1, 0.33), (0.5, 0.3)), ((0.5, 0.3), (0.92, 0.35))]
    elif kind == "farm":
        c.hill(hz - H * 0.02, H * 0.035, 3, rnd.random() * 6, (178, 206, 118), (122, 172, 92))
        c.hill(hz + H * 0.03, H * 0.03, 2.4, 2.2, (232, 206, 104), (196, 164, 74))
        for k in range(26):                               # rows of wheat
            x = W * k / 25
            c.d.line([x * 2, (hz + H * 0.02) * 2, (W * 0.5 + (x - W * 0.5) * 1.7) * 2, (hz + H * 0.14) * 2], fill=c.tint((206, 172, 72)) + (150,), width=5)
        for x, tall in ((0.13, 0.24), (0.42, 0.2), (0.92, 0.27)):
            _tree(c, W * x, hz + H * 0.05, H * tall, (106, 166, 78), notes, rnd)
        bx, by, bw, bh = W * 0.2, hz + H * 0.07, W * 0.17, H * 0.17
        c.box(bx, by - bh, bx + bw, by, (206, 78, 62), (150, 48, 46))
        c.poly([(bx - bw * 0.06, by - bh), (bx + bw * 0.16, by - bh * 1.42), (bx + bw * 0.5, by - bh * 1.64), (bx + bw * 0.84, by - bh * 1.42), (bx + bw * 1.06, by - bh)],
               (112, 82, 82), (78, 56, 62))
        c.box(bx + bw * 0.32, by - bh * 0.62, bx + bw * 0.68, by, (238, 226, 206), (206, 186, 166))
        c.poly([(bx + bw * 0.35, by - bh * 0.58), (bx + bw * 0.38, by - bh * 0.58), (bx + bw * 0.65, by), (bx + bw * 0.62, by)], (176, 62, 54))
        c.poly([(bx + bw * 0.62, by - bh * 0.58), (bx + bw * 0.65, by - bh * 0.58), (bx + bw * 0.38, by), (bx + bw * 0.35, by)], (176, 62, 54))
        mx, mt = W * 0.71, hz - H * 0.17
        c.poly([(mx - W * 0.032, hz + H * 0.07), (mx - W * 0.02, mt), (mx + W * 0.02, mt), (mx + W * 0.032, hz + H * 0.07)], (246, 238, 222), (202, 186, 166))
        c.ball(mx, mt, W * 0.023, (170, 84, 66))
        c.box(mx - W * 0.008, hz + H * 0.02, mx + W * 0.008, hz + H * 0.07, (120, 78, 56))
        notes.mill = (mx, mt + H * 0.012, H * 0.17)
        c.hill(hz + H * 0.105, H * 0.012, 4, rnd.random() * 6, (142, 192, 96), (74, 134, 70))
        for k in range(17):                               # fence
            x = W * k / 16
            c.box(x, hz + H * 0.075, x + W * 0.007, hz + H * 0.135, (246, 238, 224), (206, 192, 176))
        for y in (0.088, 0.112):
            c.box(0, hz + H * y, W, hz + H * (y + 0.009), (246, 238, 224), (216, 202, 184))
        for x in (0.08, 0.83):
            c.ball(W * x, hz + H * 0.14, H * 0.05, (228, 190, 92), 0.85)
    elif kind == "oasis":
        c.hill(hz - H * 0.02, H * 0.05, 2.4, rnd.random() * 6, (246, 210, 150), (222, 170, 108))
        c.hill(hz + H * 0.03, H * 0.035, 3.2, rnd.random() * 6, (238, 192, 128), (206, 148, 92))
        for x, tall in ((0.12, 0.5), (0.22, 0.4), (0.8, 0.52), (0.9, 0.42), (0.68, 0.34)):
            _palm(c, W * x, hz + H * 0.06, H * tall, notes)
        tx, ty = W * 0.4, hz + H * 0.065
        c.poly([(tx - W * 0.09, ty), (tx, ty - H * 0.17), (tx + W * 0.02, ty)], (196, 74, 66), (140, 44, 50))
        c.poly([(tx + W * 0.09, ty), (tx, ty - H * 0.17), (tx + W * 0.02, ty)], (238, 220, 192), (196, 168, 138))
        a, b = hz + H * 0.085, hz + H * 0.155
        c.poly([(W * k / 40, a + H * 0.008 * math.sin(k * 0.7)) for k in range(41)] + [(W * (1 - k / 40), b + H * 0.006 * math.sin(k * 0.9)) for k in range(41)],
               (112, 206, 214), (38, 140, 168))
        notes.surface = (a + H * 0.012, b - H * 0.008)
        c.poly([(W * k / 40, b - H * 0.004 + H * 0.006 * math.sin(k * 0.9)) for k in range(41)] + [(W, H), (0, H)], (240, 200, 138), (194, 138, 88))
    elif kind == "snow":
        c.hill(hz - H * 0.03, H * 0.045, 2.6, rnd.random() * 6, (232, 240, 252), (190, 208, 234))
        for k in range(9):
            _pine(c, W * (k + rnd.uniform(0.2, 0.8)) / 9, hz + H * rnd.uniform(0.0, 0.03), H * rnd.uniform(0.18, 0.28), notes, snow=True)
        notes.smoke = []
        for x, wall in ((0.18, (186, 92, 74)), (0.47, (96, 128, 158)), (0.78, (204, 156, 92))):
            w, h, y = W * 0.12, H * 0.13, hz + H * 0.07
            a = W * x
            c.box(a, y - h, a + w, y, wall, _mix(wall, (40, 30, 50), 0.35))
            c.box(a + w * 0.72, y - h * 1.75, a + w * 0.84, y - h * 1.2, (134, 96, 86))
            c.poly([(a - w * 0.1, y - h * 0.94), (a + w * 0.5, y - h * 1.7), (a + w * 1.1, y - h * 0.94)], (255, 255, 255), (208, 222, 242))
            keep, c.light = c.light, "day" if night else light
            for q in (0.14, 0.62):
                c.box(a + w * q, y - h * 0.7, a + w * (q + 0.22), y - h * 0.34, (255, 218, 130), (246, 170, 84))
            c.light = keep
            c.box(a + w * 0.42, y - h * 0.5, a + w * 0.57, y, (96, 62, 48), (70, 44, 38))
            notes.smoke.append((a + w * 0.78, y - h * 1.78))
        c.hill(hz + H * 0.09, H * 0.018, 3.4, rnd.random() * 6, (248, 252, 255), (196, 212, 236))
    else:                                                 # forest
        c.hill(hz - H * 0.01, H * 0.03, 3, rnd.random() * 6, (158, 204, 128), (104, 164, 94))
        for k in range(10):
            _tree(c, W * (k + rnd.uniform(0.2, 0.8)) / 10, hz + H * 0.03, H * rnd.uniform(0.26, 0.36), (118, 176, 98), notes, rnd)
        c.hill(hz + H * 0.05, H * 0.03, 4, rnd.random() * 6, (128, 184, 98), (80, 140, 76))
        for k in range(7):
            if 0.2 < abs(k / 6 - 0.5):
                _tree(c, W * (k + rnd.uniform(0.2, 0.8)) / 7, hz + H * 0.09, H * rnd.uniform(0.4, 0.5), (74, 142, 76), notes, rnd)
        c.hill(hz + H * 0.12, H * 0.02, 4, rnd.random() * 6, (108, 166, 84), (52, 104, 62))
    return c.done()
