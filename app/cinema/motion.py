"""Native motion engine: depth, 2.5D camera, character motion, physics,
optical flow, frame interpolation and motion tracking.

Depth comes from MiDaS small (MIT, ONNX, CPU) when its weights are in the
model folder; otherwise a vertical-gradient estimate keeps the camera moving.
Optical flow, interpolation and tracking use OpenCV when installed.
Not implemented yet (honestly listed in ``CAPABILITIES``): learned pose
estimation and learned (RIFE) interpolation, which need a GPU worker.
"""
from __future__ import annotations

import math
import random
from importlib.util import find_spec
from typing import Any, Iterable, Iterator

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from app.cinema import looks
from app.cinema.generator import Keyframe
from app.cinema.model_lab import get_model, weights_path
from app.cinema.puppets import Director
from app.cinema.resources import probe
from app.cinema.scenery import STEP, Scenery

CAPABILITIES = {
    "camera_motion": "ready: pan, tilt, zoom, dolly, tracking, orbit, close-up, wide",
    "depth_estimation": "ready: MiDaS small (ONNX, CPU) with gradient fallback",
    "parallax": "ready: depth-based 2.5D camera",
    "character_motion": "ready for Flow characters: walk, gesture, look, breathe, push, jump; generic frames need a video model",
    "lip_sync": "ready for Flow characters: mouth driven by the voice envelope; photoreal lip sync not yet",
    "physics": "ready: particles with gravity and drag (sparks, dust, rain)",
    "optical_flow": "ready: OpenCV Farneback",
    "frame_interpolation": "ready: optical-flow warping (OpenCV); RIFE needs a GPU worker",
    "motion_tracking": "ready: Lucas-Kanade feature tracking",
    "pose_estimation": "not yet: needs a pose model (e.g. an ONNX keypoint model) to be adopted",
}

_DEPTH_SESSION = None
DEPTH_MODEL_MIN_FREE_GB = 0.8


def _cv2():
    if find_spec("cv2") is None:
        return None
    import cv2  # noqa: PLC0415

    return cv2


def estimate_depth(image: Image.Image) -> tuple[np.ndarray, str]:
    """Return depth in [0, 1] (1 = near) and the method used."""
    global _DEPTH_SESSION
    w, h = image.size
    spec = get_model("midas-small")
    path = weights_path(spec) if spec else None
    cv2 = _cv2()
    # The depth model needs about 0.2 GB. On a small server the gradient below is
    # used instead, so a render can't push the whole site out of memory.
    free = probe().ram_available_gb
    roomy = _DEPTH_SESSION is not None or not free or free >= DEPTH_MODEL_MIN_FREE_GB
    if path and roomy and cv2 is not None and find_spec("onnxruntime") is not None:
        import onnxruntime as ort  # noqa: PLC0415

        if _DEPTH_SESSION is None:
            opts = ort.SessionOptions()
            opts.intra_op_num_threads = 2
            opts.enable_cpu_mem_arena = False   # give the memory back after each run
            _DEPTH_SESSION = ort.InferenceSession(str(path), opts, providers=["CPUExecutionProvider"])
        arr = np.asarray(image.convert("RGB").resize((256, 256), Image.BICUBIC), dtype=np.float32) / 255.0
        arr = (arr - np.array([0.485, 0.456, 0.406])) / np.array([0.229, 0.224, 0.225])
        inp = arr.transpose(2, 0, 1)[None].astype(np.float32)
        out = _DEPTH_SESSION.run(None, {_DEPTH_SESSION.get_inputs()[0].name: inp})[0][0]
        out = cv2.resize(out, (w, h), interpolation=cv2.INTER_CUBIC)
        lo, hi = np.percentile(out, 2), np.percentile(out, 98)
        depth = np.clip((out - lo) / max(hi - lo, 1e-6), 0, 1)
        return depth.astype(np.float32), "midas-small"
    y = np.linspace(0, 1, h, dtype=np.float32)[:, None]
    return np.repeat(y ** 1.5, w, axis=1), "gradient"


def _ease(t: float) -> float:
    return t * t * (3 - 2 * t)


def camera_path(move: str, t: float) -> dict[str, float]:
    """Camera parameters at time t in [0, 1]: zoom, pan (x, y), parallax strength."""
    e = _ease(t)
    if move == "pan":
        return {"zoom": 1.0, "x": -0.08 + 0.16 * e, "y": 0.0, "par": 0.05}
    if move == "tilt":
        return {"zoom": 1.0, "x": 0.0, "y": 0.07 - 0.14 * e, "par": 0.04}
    if move in ("zoom", "close_up"):
        return {"zoom": 1.0 + 0.35 * e, "x": 0.0, "y": -0.02 * e, "par": 0.0}
    if move == "dolly":
        return {"zoom": 1.0 + 0.18 * e, "x": 0.0, "y": 0.0, "par": 0.06 * e}
    if move == "tracking":
        return {"zoom": 1.05, "x": -0.1 + 0.2 * e, "y": 0.0, "par": 0.09}
    if move == "orbit":
        a = e * math.pi * 0.5
        return {"zoom": 1.05, "x": 0.08 * math.sin(a), "y": 0.0, "par": 0.1 * math.sin(a)}
    if move == "wide":
        return {"zoom": 1.2 - 0.2 * e, "x": 0.0, "y": 0.0, "par": 0.02}
    return {"zoom": 1.0, "x": 0.0, "y": 0.0, "par": 0.0}


class Particles:
    """Tiny physics: particles with gravity and air drag, integrated per frame."""

    def __init__(self, kind: str, w: int, h: int, seed: int):
        self.kind, self.w, self.h = kind, w, h
        rnd = random.Random(seed)
        n = {"sparks": 120, "dust": 80, "rain": 220}.get(kind, 0)
        self.p = np.array([[rnd.random() * w, rnd.random() * h * (0.6 if kind == "sparks" else 1.0),
                            rnd.uniform(-30, 30), rnd.uniform(-120, 20)] for _ in range(n)], dtype=np.float32)
        self.g = {"sparks": 220.0, "dust": 8.0, "rain": 900.0}.get(kind, 0.0)
        self.drag = {"sparks": 0.6, "dust": 0.2, "rain": 0.05}.get(kind, 0.0)

    def step(self, dt: float) -> None:
        if not len(self.p):
            return
        self.p[:, 3] += self.g * dt
        self.p[:, 2:4] *= (1 - self.drag * dt)
        self.p[:, 0:2] += self.p[:, 2:4] * dt
        out = (self.p[:, 1] > self.h) | (self.p[:, 0] < 0) | (self.p[:, 0] > self.w)
        self.p[out, 1] = 0
        self.p[out, 3] = 0

    def draw(self, frame: np.ndarray) -> None:
        colour = {"sparks": (255, 190, 90), "dust": (230, 210, 170), "rain": (170, 190, 230)}.get(self.kind)
        if colour is None:
            return
        xs = self.p[:, 0].astype(int).clip(0, frame.shape[1] - 2)
        ys = self.p[:, 1].astype(int).clip(0, frame.shape[0] - 2)
        for dx, dy in ((0, 0), (1, 0), (0, 1)):
            frame[ys + dy, xs + dx] = colour


def _warp(bg: np.ndarray, depth: np.ndarray | None, cam: dict[str, float],
          out_size: tuple[int, int], bend: tuple[np.ndarray, np.ndarray] | None = None) -> np.ndarray:
    """Crop a moving camera window from the overscanned keyframe, with parallax."""
    cv2 = _cv2()
    H, W = bg.shape[:2]
    ow, oh = out_size
    base = 1.25   # at zoom 1 the window covers 80% of the keyframe, leaving room to pan
    cw, ch = W / (base * cam["zoom"]), H / (base * cam["zoom"])
    cx = W / 2 + cam["x"] * W
    cy = H / 2 + cam["y"] * H
    xs = np.linspace(cx - cw / 2, cx + cw / 2, ow, dtype=np.float32)
    ys = np.linspace(cy - ch / 2, cy + ch / 2, oh, dtype=np.float32)
    mx, my = np.meshgrid(xs, ys)
    if cam["par"] and depth is not None and depth.shape == (H, W):
        sample = depth[np.clip(my.astype(int), 0, H - 1), np.clip(mx.astype(int), 0, W - 1)]
        mx = mx - (sample - 0.5) * cam["par"] * W * 0.5
    if bend is not None and cv2 is not None:       # wind and water move the picture itself
        gx, gy = mx.astype(np.float32) / STEP, my.astype(np.float32) / STEP
        dx, dy = (cv2.remap(b, gx, gy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE) for b in bend)
        mx, my = mx - dx, my - dy
    mx = np.clip(mx, 0, W - 1).astype(np.float32)
    my = np.clip(my, 0, H - 1).astype(np.float32)
    if cv2 is not None:
        return cv2.remap(bg, mx, my, interpolation=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
    return bg[my.astype(int), mx.astype(int)]


def _shadow(img: Image.Image, x: float, y: float, r: float, height: int) -> None:
    """A soft patch of shade that ties the feet to the ground."""
    r = max(4.0, r)
    flat = r * 0.24
    shade = Image.new("L", (int(r * 2) + 4, int(flat * 2) + 4), 0)
    ImageDraw.Draw(shade).ellipse([2, 2, r * 2, flat * 2], fill=64)
    img.paste((0, 0, 0), (int(x - r), int(y - height * 0.008 - flat)), shade.filter(ImageFilter.GaussianBlur(max(1, height // 240))))


def animate(kf: Keyframe, *, move: str, duration: float, fps: int, out_size: tuple[int, int],
            envelope: list[float] | None = None, speakers: list[str] | None = None,
            turns: list[tuple[str, float, float]] | None = None,
            particles: str | None = None) -> Iterator[np.ndarray]:
    """Yield RGB frames (H, W, 3) for one scene. ``turns`` says who speaks when: (character, start, end)."""
    bg = np.asarray(kf.background.convert("RGB"))
    depth, method = estimate_depth(kf.background)
    if kf.generator == "flow-procedural" and method != "gradient":
        # Painted scenes have flat skies that confuse monocular depth; blend in the
        # painter's own layering (far at the top, near at the bottom).
        h_, w_ = depth.shape
        grad = np.repeat((np.linspace(0, 1, h_, dtype=np.float32) ** 1.5)[:, None], w_, axis=1)
        depth = 0.35 * depth + 0.65 * grad
    n = max(2, int(round(duration * fps)))
    H, W = bg.shape[:2]
    sim = Particles(particles or "", out_size[0], out_size[1], kf.seed) if particles else None
    speakers = speakers or []
    ow, oh = out_size
    scenery = Scenery(bg, kf.notes, kf.seed) if kf.notes is not None else None
    if turns is None:
        turns = [(who, 0.0, duration) for who in speakers]
    director = Director([sp.character_id for sp in kf.sprites], [sp.x for sp in kf.sprites], duration=duration, seed=kf.seed,
                        aspect=ow / oh, turns=turns, envelope=envelope or [], action=kf.action,
                        close=any(sp.y > 0.9 for sp in kf.sprites)) if kf.sprites else None
    for i in range(n):
        t = i / (n - 1)
        cam = camera_path(move, t)
        sec = i / fps
        img = Image.fromarray(_warp(scenery.paint(sec) if scenery else bg, depth, cam, out_size,
                                    scenery.bend(sec) if scenery else None))
        # characters sit on the near plane: they move with the camera pan (parallax = near)
        stand = [sp.x * ow - cam["x"] * ow * 1.6
                 + ((t - 0.5) * ow * 0.04 * (1 if k % 2 == 0 else -1) if move in ("tracking", "pan") else 0)
                 for k, sp in enumerate(kf.sprites)]
        if len(stand) > 1:                     # a group moves together, so the camera never leaves one outside
            half = [sp.image.width * cam["zoom"] * sp.scale * 0.46 for sp in kf.sprites]
            left, right = min(p - h for p, h in zip(stand, half)), max(p + h for p, h in zip(stand, half))
            shift = max(0.0, -left) - max(0.0, right - ow)
            stand = [p + shift for p in stand]
        for k, (sp, act) in enumerate(zip(kf.sprites, director.frame(sec, 1 / fps) if director else ())):
            scale = cam["zoom"] * sp.scale * act.scale
            if sp.paint:
                sprite = sp.paint(act.pose, max(8, int(sp.height * scale)))
            else:
                sprite = sp.image.resize((max(1, int(sp.image.width * scale)), max(1, int(sp.image.height * scale))), Image.BILINEAR)
            sw, sh = sprite.size
            px = stand[k] + act.dx * oh
            if not (director.entering == k and abs(act.dx) > 0.06) and len(stand) > 1:
                px = min(max(px, sw * 0.44), ow - sw * 0.44)
            ground = sp.y * oh + (act.scale - 1) * oh * 0.12          # a step towards the audience is a step down
            # When the figure outgrows the frame, let the legs leave it, never the head.
            ground += max(0.0, oh * 0.05 - (ground - sh * (1 - sp.empty)))
            _shadow(img, px, ground, sw * 0.22 * (1 - 4 * act.lift), oh)
            if abs(act.lean) > 0.004:                                  # leaning: the feet stay, the head goes
                pad = int(abs(act.lean) * sh) + 1
                sprite = sprite.transform((sw + 2 * pad, sh), Image.AFFINE, (1, act.lean, -act.lean * sh - pad, 0, 1, 0), Image.BILINEAR)
                sw += 2 * pad
            img.paste(sprite, (int(px - sw / 2), int(ground - act.lift * oh - sh)), sprite)
        out = looks.page(np.asarray(img), kf.look).copy()
        if sim is not None:
            sim.step(1 / fps)
            sim.draw(out)
        yield out


# ── Optical flow, interpolation and tracking ─────────────────────────────────

def optical_flow(a: np.ndarray, b: np.ndarray) -> np.ndarray | None:
    cv2 = _cv2()
    if cv2 is None:
        return None
    ga = cv2.cvtColor(a, cv2.COLOR_RGB2GRAY)
    gb = cv2.cvtColor(b, cv2.COLOR_RGB2GRAY)
    return cv2.calcOpticalFlowFarneback(ga, gb, None, 0.5, 3, 15, 3, 5, 1.2, 0)


def interpolate_pair(a: np.ndarray, b: np.ndarray, t: float = 0.5) -> np.ndarray:
    """Synthesise an in-between frame by warping both neighbours along the flow."""
    cv2 = _cv2()
    flow = optical_flow(a, b)
    if cv2 is None or flow is None:
        return ((1 - t) * a.astype(np.float32) + t * b.astype(np.float32)).astype(np.uint8)
    h, w = a.shape[:2]
    gx, gy = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
    wa = cv2.remap(a, gx - flow[..., 0] * t, gy - flow[..., 1] * t, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    wb = cv2.remap(b, gx + flow[..., 0] * (1 - t), gy + flow[..., 1] * (1 - t), cv2.INTER_LINEAR,
                   borderMode=cv2.BORDER_REPLICATE)
    return ((1 - t) * wa.astype(np.float32) + t * wb.astype(np.float32)).astype(np.uint8)


def interpolate(frames: Iterable[np.ndarray], factor: int = 2) -> Iterator[np.ndarray]:
    """Multiply the frame rate by ``factor`` using optical-flow warping, holding only two frames."""
    previous = None
    for frame in frames:
        if previous is not None:
            yield previous
            for k in range(1, factor):
                yield interpolate_pair(previous, frame, k / factor)
        previous = frame
    if previous is not None:
        yield previous


def grey(frame: np.ndarray) -> np.ndarray:
    """One-channel copy for motion tracking: a third of the memory."""
    cv2 = _cv2()
    return cv2.cvtColor(frame, cv2.COLOR_RGB2GRAY) if cv2 is not None else frame.mean(axis=2).astype(np.uint8)


def track_motion(frames: list[np.ndarray], step: int = 3) -> dict[str, Any]:
    """Lucas-Kanade tracking: dominant direction and speed (pixels/frame)."""
    cv2 = _cv2()
    if cv2 is None or len(frames) < 2:
        return {"available": False}
    vectors = []
    for a, b in zip(frames[::step], frames[step::step]):
        ga, gb = (f if f.ndim == 2 else grey(f) for f in (a, b))
        pts = cv2.goodFeaturesToTrack(ga, maxCorners=150, qualityLevel=0.01, minDistance=8)
        if pts is None:
            continue
        nxt, st, _ = cv2.calcOpticalFlowPyrLK(ga, gb, pts, None)
        good = st.reshape(-1) == 1
        if good.any():
            vectors.append(((nxt[good] - pts[good]).reshape(-1, 2)).mean(axis=0) / step)
    if not vectors:
        return {"available": True, "tracked": 0, "speed": 0.0, "direction": "static"}
    v = np.mean(vectors, axis=0)
    speed = float(np.hypot(*v))
    if speed < 0.15:
        direction = "static"
    elif abs(v[0]) >= abs(v[1]):
        direction = "right" if v[0] > 0 else "left"
    else:
        direction = "down" if v[1] > 0 else "up"
    return {"available": True, "tracked": len(vectors), "speed": round(speed, 3),
            "dx": round(float(v[0]), 3), "dy": round(float(v[1]), 3), "direction": direction}
