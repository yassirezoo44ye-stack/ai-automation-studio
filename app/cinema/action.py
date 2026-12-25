"""Action editor: turns a scene's pictures into fast shots, as anime fights are cut.

One scene holds one to four still pictures. The editor cuts between them in
shots of about one to three seconds and gives each shot a camera move, a depth
effect and, where a blow lands, a zoom kick, shake, flash and debris. The same
cue list drives the sound effects (see ``score.py``), so every hit is heard on
the frame where it is seen.

Bright flashes stay below two a second, inside the three-a-second limit for
photosensitive viewers (WCAG 2.3.1).
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Any, Iterator

import numpy as np
from PIL import Image

from app.cinema.motion import _cv2, _ease, _warp, estimate_depth

FPS = 24
MIN_FLASH_GAP = 0.6
# (average shot length, camera moves, share of shots with a hit)
PACE: dict[str, tuple[float, tuple[str, ...], float]] = {
    "setup":      (2.6, ("push", "drift", "rise"), 0.0),
    "inciting":   (2.2, ("push", "drift", "crash"), 0.2),
    "rising":     (1.5, ("whip", "charge", "crash"), 0.6),
    "climax":     (1.2, ("charge", "crash", "whip"), 0.8),
    "resolution": (3.2, ("pull", "rise", "push"), 0.0),
}


@dataclass
class Shot:
    start: float
    seconds: float
    picture: int
    move: str
    side: int            # -1 or 1: which way the camera travels
    hit: float | None    # seconds into the shot when the blow lands
    lines: bool          # speed lines


def cut(duration: float, pictures: int, beat: str, seed: int) -> list[Shot]:
    """The scene's shots: they fill it exactly, and never repeat a picture back to back."""
    average, moves, hits = PACE.get(beat, PACE["rising"])
    count = max(1, pictures if duration / average < pictures <= duration else round(duration / average))
    rnd = random.Random(seed)
    weights = [rnd.uniform(0.8, 1.25) for _ in range(count)]
    edges = [round(duration * sum(weights[:i]) / sum(weights) * FPS) / FPS for i in range(count)] + [duration]
    shots: list[Shot] = []
    last_hit = -9.0
    for i in range(count):
        start, seconds = edges[i], edges[i + 1] - edges[i]
        hit = None
        at = min(0.35, seconds * 0.35)
        if rnd.random() < hits and start + at - last_hit >= MIN_FLASH_GAP and seconds > 0.6:
            hit, last_hit = at, start + at
        move = moves[(i + seed) % len(moves)]
        shots.append(Shot(start, seconds, i % max(1, pictures), move, 1 if (i + seed) % 2 else -1, hit,
                          move == "charge"))
    return shots


def cues(shots: list[Shot], beat: str) -> list[tuple[float, str]]:
    """(time, effect name) for the sound track."""
    out: list[tuple[float, str]] = []
    for i, s in enumerate(shots):
        if s.move in ("whip", "charge", "crash"):
            out.append((s.start, "whoosh"))
        if s.hit is not None:
            big = beat == "climax" and i >= len(shots) - 2
            out.append((s.start + s.hit, "explosion" if big else "clash" if i % 3 == 2 else "impact"))
    if beat == "inciting" and shots:
        end = shots[-1].start + shots[-1].seconds
        out.append((max(0.0, end - 1.8), "riser"))
    return sorted(out)


def _camera(shot: Shot, sec: float, rnd_phase: float) -> dict[str, float]:
    t = min(1.0, sec / max(shot.seconds, 1e-3))
    e = _ease(t)
    cam = {"zoom": 1.06, "x": 0.0, "y": 0.0, "par": 0.0}
    if shot.move == "push":
        cam.update(zoom=1.0 + 0.16 * e, par=0.05 * (e - 0.5))
    elif shot.move == "pull":
        cam.update(zoom=1.22 - 0.2 * e, par=0.04 * (0.5 - e))
    elif shot.move == "drift":
        cam.update(x=shot.side * (0.05 - 0.1 * e), par=shot.side * 0.07 * (e - 0.5))
    elif shot.move == "rise":
        cam.update(y=0.06 - 0.12 * e, par=shot.side * 0.04 * (e - 0.5))
    elif shot.move == "whip":      # arrives fast, then keeps creeping
        settle = 1 - math.exp(-sec * 16)
        cam.update(x=shot.side * 0.095 * (1 - settle) - shot.side * 0.02 * e, zoom=1.1 + 0.06 * e, par=shot.side * 0.05 * e)
    elif shot.move == "crash":     # snaps in, overshoots a little, then creeps
        snap = 1 - math.exp(-sec * 13) * math.cos(sec * 20)
        cam.update(zoom=1.0 + 0.24 * snap + 0.06 * e, y=-0.02 * snap)
    elif shot.move == "charge":    # accelerates towards the viewer
        cam.update(zoom=1.02 + 0.42 * t ** 2.2, par=0.06 * t, x=0.006 * math.sin(sec * 31), y=0.008 * math.sin(sec * 37))
    if shot.hit is not None and sec >= shot.hit:
        k = math.exp(-(sec - shot.hit) * 7)
        cam["zoom"] += 0.14 * k
        cam["x"] += 0.022 * k * math.sin(sec * 83 + rnd_phase)
        cam["y"] += 0.026 * k * math.cos(sec * 97 + rnd_phase)
    return cam


def _speed_lines(size: tuple[int, int], seed: int) -> np.ndarray:
    """White streaks pointing at the middle, leaving the middle clear."""
    cv2 = _cv2()
    w, h = size
    img = np.zeros((h, w, 3), np.uint8)
    if cv2 is None:
        return img
    rnd = random.Random(seed)
    cx, cy, far = w / 2, h * 0.48, math.hypot(w, h) * 0.6
    for _ in range(80):
        a = rnd.uniform(0, 2 * math.pi)
        near, half = far * rnd.uniform(0.55, 0.85), rnd.uniform(0.002, 0.009)
        pts = np.array([(cx + math.cos(a) * near, cy + math.sin(a) * near * 0.8),
                        (cx + math.cos(a - half) * far * 1.4, cy + math.sin(a - half) * far * 1.4),
                        (cx + math.cos(a + half) * far * 1.4, cy + math.sin(a + half) * far * 1.4)], np.int32)
        shade = rnd.randint(60, 150)
        cv2.fillPoly(img, [pts], (shade, shade, shade), cv2.LINE_AA)
    return img


class Embers:
    """Glowing dust that rises; a hit throws a burst of it outwards."""

    def __init__(self, size: tuple[int, int], count: int, seed: int):
        self.w, self.h = size
        self.rng = np.random.default_rng(seed)
        r = self.rng
        self.p = np.stack([r.uniform(0, self.w, count), r.uniform(0, self.h, count),
                           r.normal(0, self.w * 0.03, count), -r.uniform(0.04, 0.16, count) * self.h], 1)
        self.r = r.uniform(0.6, 2.1, count) * self.h / 720 + 0.4

    def burst(self) -> None:
        n = len(self.p) // 2
        a = self.rng.uniform(0, 2 * math.pi, n)
        v = self.rng.uniform(0.3, 1.3, n) * self.w
        self.p[:n] = np.stack([np.full(n, self.w / 2), np.full(n, self.h * 0.55), np.cos(a) * v, np.sin(a) * v], 1)

    def draw(self, frame: np.ndarray, dt: float) -> None:
        cv2 = _cv2()
        self.p[:, :2] += self.p[:, 2:] * dt
        self.p[:, 2:] *= 1 - 1.6 * dt
        self.p[:, 3] -= 0.12 * self.h * dt
        gone = (self.p[:, 1] < 0) | (self.p[:, 0] < 0) | (self.p[:, 0] > self.w)
        n = int(gone.sum())
        if n:
            self.p[gone] = np.stack([self.rng.uniform(0, self.w, n), np.full(n, float(self.h)),
                                     self.rng.normal(0, self.w * 0.03, n), np.full(n, -0.1 * self.h)], 1)
        if cv2 is None:
            return
        for (x, y, vx, vy), r in zip(self.p, self.r):
            tail = (int((x - vx * 0.02) * 8), int((y - vy * 0.02) * 8))
            cv2.line(frame, (int(x * 8), int(y * 8)), tail, (255, 176, 84), max(1, round(r)), cv2.LINE_AA, 3)


def load_picture(img: Image.Image, size: tuple[int, int]) -> np.ndarray:
    """Fill the frame with the picture (a quarter larger, for camera moves); crop, never stretch."""
    w, h = int(size[0] * 1.25), int(size[1] * 1.25)
    img = img.convert("RGB")
    k = max(w / img.width, h / img.height)
    img = img.resize((max(w, round(img.width * k)), max(h, round(img.height * k))), Image.LANCZOS)
    left = (img.width - w) // 2
    top = int((img.height - h) * 0.35)     # faces sit in the upper part
    return np.asarray(img.crop((left, top, left + w, top + h)))


def frames(pictures: list[Image.Image], shots: list[Shot], size: tuple[int, int], *, duration: float,
           beat: str, seed: int) -> Iterator[np.ndarray]:
    """Yield RGB frames at ``FPS``; one picture is held in memory at a time."""
    cv2 = _cv2()
    total = max(2, int(round(duration * FPS)))
    embers = Embers(size, {"climax": 70, "rising": 45}.get(beat, 26), seed)
    streaks: list[np.ndarray] = []
    shown, bg, depth = -1, None, None
    k = 0
    for i in range(total):
        sec = i / FPS
        while k + 1 < len(shots) and sec >= shots[k + 1].start - 1e-6:
            k += 1
        shot = shots[k]
        if shot.picture != shown:
            bg = load_picture(pictures[shot.picture], size)
            depth, method = estimate_depth(Image.fromarray(bg))
            if cv2 is not None and method != "gradient":   # soft edges: a hard step tears the outline
                depth = cv2.GaussianBlur(depth, (0, 0), size[0] / 90)
            shown = shot.picture
        local = sec - shot.start
        frame = _warp(bg, depth, _camera(shot, local, seed % 7), size)   # type: ignore[arg-type]
        if cv2 is not None:
            if shot.move == "whip" and local < 0.13:
                width = int(size[0] * 0.09 * (1 - local / 0.13)) | 1
                frame = cv2.blur(frame, (width, 1))
            if shot.lines or (shot.hit is not None and 0 <= local - shot.hit < 0.3):
                if not streaks:
                    streaks = [_speed_lines(size, seed + j) for j in range(3)]
                frame = cv2.add(frame, streaks[(i // 2) % 3])
        frame = np.ascontiguousarray(frame).copy()
        if shot.hit is not None:
            since = local - shot.hit
            if 0 <= since < 1 / FPS:
                embers.burst()
            if 0 <= since < 4 / FPS and cv2 is not None:
                white = (0.75, 0.5, 0.28, 0.12)[min(3, int(since * FPS + 1e-6))]
                frame = cv2.addWeighted(frame, 1 - white, np.full_like(frame, 255), white, 0)
        embers.draw(frame, 1 / FPS)
        yield frame
