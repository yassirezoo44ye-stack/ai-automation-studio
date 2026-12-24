"""Native generation engine: keyframes, character sheets and video frames.

Generators, best first:
  * ``DiffusersImageGenerator`` / ``DiffusersVideoGenerator`` — open-source
    models (SD 1.5, FLUX schnell, Wan2.1) run by Flow on its own GPU worker.
    Loaded lazily and only when the Model Lab says the host can carry them.
  * ``ProceduralGenerator`` — Flow's built-in painter. It is not a diffusion
    model: it draws stylised scenes from the storyboard (sky, light, terrain,
    characters as separate layers) so the motion engine can animate each
    character and the pipeline can always finish on a plain CPU.
"""
from __future__ import annotations

import math
import random
import re
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from app.cinema.model_lab import get_model, status_for, weights_path
from app.cinema.story import LIGHTING


def _rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _mix(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))  # type: ignore[return-value]


@dataclass
class Sprite:
    """A character layer the motion engine can move independently."""
    character_id: str
    image: Image.Image            # RGBA, mouth closed
    image_open: Image.Image       # RGBA, mouth open (for lip sync)
    x: float                      # centre, as a fraction of frame width
    y: float                      # feet, as a fraction of frame height
    scale: float = 1.0


@dataclass
class Keyframe:
    background: Image.Image       # RGB, larger than the output frame for camera moves
    sprites: list[Sprite] = field(default_factory=list)
    generator: str = "flow-procedural"
    seed: int = 0

    def flatten(self) -> Image.Image:
        frame = self.background.convert("RGBA")
        w, h = frame.size
        for sp in self.sprites:
            img = sp.image
            if sp.scale != 1.0:
                img = img.resize((max(1, int(img.width * sp.scale)), max(1, int(img.height * sp.scale))), Image.LANCZOS)
            frame.alpha_composite(img, (int(sp.x * w - img.width / 2), int(sp.y * h - img.height)))
        return frame.convert("RGB")


# ── Character painter ────────────────────────────────────────────────────────

def paint_character(char: dict[str, Any], height: int, *, style: str, mouth_open: bool = False,
                    expression: str = "neutral") -> Image.Image:
    """Draw the same character identically every time (palette + seed fixed)."""
    rnd = random.Random(char["seed"])
    w = int(height * 0.55)
    img = Image.new("RGBA", (w, height), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    main, second, light = (_rgb(c) for c in char["palette"][:3])
    outline = (20, 20, 28, 255) if style == "anime" else None
    ow = max(2, height // 90) if outline else 0
    robot = bool(re.search(r"robot|روبوت|machine", char.get("appearance", ""), re.I))
    cx = w / 2
    if robot:
        r = height * 0.22
        body_top = height * 0.38
        d.ellipse([cx - r, body_top, cx + r, body_top + 2 * r], fill=light + (255,), outline=outline, width=ow)
        d.rectangle([cx - r * 0.9, body_top + r * 0.9, cx + r * 0.9, body_top + r * 1.1], fill=second + (255,))
        eye_r = r * 0.28
        d.ellipse([cx - eye_r, body_top + r * 0.35, cx + eye_r, body_top + r * 0.35 + 2 * eye_r],
                  fill=main + (255,), outline=outline, width=ow)
        glow = 0.6 if mouth_open else 0.25
        d.ellipse([cx - eye_r * 0.4, body_top + r * 0.55, cx + eye_r * 0.4, body_top + r * 0.55 + eye_r * 0.8],
                  fill=_mix(main, (255, 255, 255), glow) + (255,))
        d.line([cx, body_top, cx, body_top - r * 0.5], fill=second + (255,), width=max(2, height // 60))
        d.ellipse([cx - r * 0.12, body_top - r * 0.62, cx + r * 0.12, body_top - r * 0.38], fill=main + (255,))
        return img
    skin = (196, 140, 104) if rnd.random() > 0.4 else (224, 172, 128)
    head_r = height * 0.11
    head_cy = height * 0.16
    # body / outfit
    d.rounded_rectangle([cx - w * 0.28, head_cy + head_r * 0.9, cx + w * 0.28, height * 0.66],
                        radius=int(w * 0.12), fill=main + (255,), outline=outline, width=ow)
    # scarf / accent (identity marker)
    d.rectangle([cx - w * 0.26, head_cy + head_r * 1.0, cx + w * 0.26, head_cy + head_r * 1.45], fill=second + (255,))
    # legs
    for side in (-1, 1):
        d.rounded_rectangle([cx + side * w * 0.04 - (w * 0.09 if side < 0 else 0), height * 0.64,
                             cx + side * w * 0.04 + (w * 0.09 if side > 0 else 0), height * 0.98],
                            radius=int(w * 0.04), fill=_mix(second, (30, 30, 40), 0.5) + (255,), outline=outline, width=ow)
    # head and hair
    d.ellipse([cx - head_r, head_cy - head_r, cx + head_r, head_cy + head_r], fill=skin + (255,), outline=outline, width=ow)
    hair = _mix(main, (15, 10, 10), 0.75)
    d.chord([cx - head_r * 1.05, head_cy - head_r * 1.1, cx + head_r * 1.05, head_cy + head_r * 0.5], 180, 360, fill=hair + (255,))
    # eyes
    for side in (-1, 1):
        ex = cx + side * head_r * 0.38
        ey = head_cy + head_r * 0.05
        er = head_r * (0.16 if expression == "surprised" else 0.11)
        d.ellipse([ex - er, ey - er, ex + er, ey + er], fill=(25, 20, 20, 255))
    # mouth
    my = head_cy + head_r * 0.55
    if mouth_open:
        d.ellipse([cx - head_r * 0.18, my - head_r * 0.1, cx + head_r * 0.18, my + head_r * 0.2], fill=(90, 30, 30, 255))
    elif expression == "smile":
        d.arc([cx - head_r * 0.3, my - head_r * 0.25, cx + head_r * 0.3, my + head_r * 0.15], 20, 160, fill=(90, 30, 30, 255), width=max(2, height // 120))
    else:
        d.line([cx - head_r * 0.2, my, cx + head_r * 0.2, my], fill=(90, 30, 30, 255), width=max(2, height // 140))
    return img


def character_sheet(char: dict[str, Any], *, style: str = "cinematic", height: int = 360) -> Image.Image:
    """Reference sheet: one pose per expression, used as the visual memory."""
    poses = [paint_character(char, height, style=style, expression=e) for e in char["expressions"]]
    sheet = Image.new("RGB", (sum(p.width for p in poses) + 20 * (len(poses) + 1), height + 40), (240, 240, 236))
    x = 20
    for p in poses:
        sheet.paste(p, (x, 20), p)
        x += p.width + 20
    return sheet


# ── Background painter ───────────────────────────────────────────────────────

ELEMENT_WORDS = {
    "lighthouse": r"lighthouse|فنار|منارة",
    "boat": r"boat|ship|قارب|سفينة",
    "palm": r"palm|نخل",
    "lantern": r"lantern|فانوس",
}


def scene_elements(scene: dict[str, Any]) -> list[dict[str, Any]]:
    """Elements to place: explicit ``scene['elements']`` win, else keywords in the prompt."""
    explicit = scene.get("elements")
    if isinstance(explicit, list) and explicit:
        out = []
        for e in explicit[:8]:
            if isinstance(e, dict) and e.get("kind") in ELEMENT_WORDS:
                out.append({"kind": e["kind"], "x": float(e.get("x", 0.75)), "scale": float(e.get("scale", 1.0)),
                            "on": bool(e.get("on", True))})
        return out
    text = f"{scene.get('prompt', '')} {scene.get('description', '')}"
    lit = scene.get("beat") in ("climax", "resolution")
    defaults = {"lighthouse": 0.78, "boat": 0.2, "palm": 0.12, "lantern": 0.62}
    return [{"kind": k, "x": defaults[k], "scale": 1.0, "on": lit}
            for k, pat in ELEMENT_WORDS.items() if re.search(pat, text, re.I)]


def _draw_element(d: ImageDraw.ImageDraw, el: dict[str, Any], W: int, H: int, horizon: float, rnd: random.Random) -> None:
    x = el["x"] * W
    k = el["scale"]
    if el["kind"] == "lighthouse":
        top, base = horizon - H * 0.42 * k, horizon + H * 0.02
        half_b, half_t = W * 0.035 * k, W * 0.022 * k
        d.polygon([(x - half_b, base), (x + half_b, base), (x + half_t, top), (x - half_t, top)], fill=(236, 232, 222, 255))
        for band in range(1, 4):
            y0 = top + (base - top) * band / 4
            hw = half_t + (half_b - half_t) * band / 4
            d.rectangle([x - hw, y0 - H * 0.02 * k, x + hw, y0], fill=(196, 52, 52, 255))
        d.rectangle([x - half_t * 1.2, top - H * 0.05 * k, x + half_t * 1.2, top], fill=(40, 40, 48, 255))
        lamp = (255, 236, 150, 255) if el["on"] else (80, 80, 90, 255)
        d.ellipse([x - half_t * 0.7, top - H * 0.045 * k, x + half_t * 0.7, top - H * 0.005 * k], fill=lamp)
        if el["on"]:
            d.polygon([(x, top - H * 0.025 * k), (x - W * 0.45, top - H * 0.12), (x - W * 0.45, top + H * 0.06)],
                      fill=(255, 240, 170, 60))
    elif el["kind"] == "boat":
        y = horizon + H * 0.05
        bw = W * 0.06 * k
        d.polygon([(x - bw, y), (x + bw, y), (x + bw * 0.7, y + H * 0.025 * k), (x - bw * 0.7, y + H * 0.025 * k)],
                  fill=(60, 40, 30, 255))
        d.line([x, y, x, y - H * 0.08 * k], fill=(60, 40, 30, 255), width=max(2, W // 500))
        d.polygon([(x, y - H * 0.08 * k), (x, y - H * 0.01), (x + bw * 0.8, y - H * 0.01)], fill=(240, 236, 226, 255))
        if el["on"]:
            d.ellipse([x - 4, y - H * 0.09 * k - 4, x + 4, y - H * 0.09 * k + 4], fill=(255, 220, 120, 255))
    elif el["kind"] == "palm":
        base = horizon + H * 0.04
        d.line([x, base, x + W * 0.01, base - H * 0.25 * k], fill=(90, 60, 40, 255), width=max(3, W // 200))
        for a in range(6):
            ang = a / 6 * math.pi
            d.line([x + W * 0.01, base - H * 0.25 * k,
                    x + W * 0.01 + math.cos(ang) * W * 0.05 * k, base - H * 0.25 * k + math.sin(ang) * H * 0.04],
                   fill=(40, 110, 60, 255), width=max(3, W // 250))
    elif el["kind"] == "lantern":
        y = horizon - H * 0.05
        d.rectangle([x - W * 0.01, y - H * 0.04, x + W * 0.01, y], fill=(255, 200, 90, 230 if el["on"] else 140))


def _terrain_kind(prompt: str) -> str:
    p = prompt.lower()
    if re.search(r"sea|ocean|بحر|بحّار|شاطئ|ميناء|boat|قارب", p):
        return "sea"
    if re.search(r"city|street|مدينة|شارع|برج|tower", p):
        return "city"
    if re.search(r"product|منتج|studio", p):
        return "studio"
    return "desert"


class ProceduralGenerator:
    id = "flow-procedural"
    kind = "procedural"

    def keyframe(self, scene: dict[str, Any], characters: list[dict[str, Any]], *, size: tuple[int, int],
                 style: str, overscan: float = 1.3) -> Keyframe:
        W, H = int(size[0] * overscan), int(size[1] * overscan)
        light = LIGHTING.get(scene.get("lighting", "day"), LIGHTING["day"])
        top, bottom = (_rgb(c) for c in light["sky"])
        rnd = random.Random(scene.get("seed", 0))
        y = np.linspace(0, 1, H)[:, None, None]
        sky = (np.array(top)[None, None, :] * (1 - y) + np.array(bottom)[None, None, :] * y)
        bg = Image.fromarray(np.repeat(sky, W, axis=1).astype(np.uint8), "RGB")
        d = ImageDraw.Draw(bg, "RGBA")
        horizon = H * (0.62 if scene.get("framing") != "close" else 0.72)
        lighting = scene.get("lighting", "day")
        if lighting in ("night", "dusk"):
            for _ in range(int(W * H / 9000)):
                sx, sy = rnd.random() * W, rnd.random() * horizon * 0.9
                b = rnd.randint(150, 255)
                d.point((sx, sy), fill=(b, b, b, 255))
            mx, my, mr = W * 0.78, H * 0.18, H * 0.06
            d.ellipse([mx - mr, my - mr, mx + mr, my + mr], fill=(245, 240, 220, 255))
        else:
            sx = W * (0.25 if lighting == "dawn" else 0.7)
            sy = horizon * (0.85 if lighting in ("dawn", "golden") else 0.3)
            for k, alpha in ((3.0, 30), (2.0, 50), (1.0, 255)):
                r = H * 0.05 * k
                d.ellipse([sx - r, sy - r, sx + r, sy + r], fill=(255, 236, 180, alpha))
        kind = _terrain_kind(scene.get("prompt", ""))
        for layer in range(3):   # far → near, each darker: gives the depth model clear cues
            t = layer / 2
            base_y = horizon + (H - horizon) * 0.25 * layer
            if kind == "sea" and layer > 0:
                col = _mix((20, 60, 110), (8, 25, 50), t)
                d.rectangle([0, base_y, W, H], fill=col + (255,))
                for _ in range(40):
                    wx, wy = rnd.random() * W, base_y + rnd.random() * (H - base_y)
                    d.line([wx, wy, wx + W * 0.03, wy], fill=(200, 220, 255, 90), width=2)
                continue
            if kind == "city" and layer == 0:
                x = 0.0
                while x < W:
                    bw, bh = rnd.uniform(0.04, 0.09) * W, rnd.uniform(0.1, 0.3) * H
                    d.rectangle([x, horizon - bh, x + bw, H], fill=(30, 34, 50, 255))
                    for wy in np.arange(horizon - bh + 8, horizon - 6, 14):
                        for wx in np.arange(x + 5, x + bw - 6, 11):
                            if rnd.random() > 0.55:
                                d.rectangle([wx, wy, wx + 4, wy + 6], fill=(255, 210, 120, 220))
                    x += bw + 3
                continue
            col = _mix(_mix(bottom, (194, 150, 98), 0.6), (70, 45, 30), t)
            if kind == "studio":
                col = _mix((70, 70, 70), (25, 25, 25), t)
            pts = [(0, H)]
            amp = H * (0.03 + 0.02 * layer)
            phase = rnd.random() * 6.28
            for xi in range(0, W + 40, 40):
                pts.append((xi, base_y - amp * math.sin(xi / W * (3 + layer) * 3.14 + phase)))
            pts.append((W, H))
            d.polygon(pts, fill=col + (255,))
        for el in scene_elements(scene):
            _draw_element(d, el, W, H, horizon, rnd)
        if style == "cinematic":
            bg = bg.filter(ImageFilter.GaussianBlur(radius=0.6))
        sprites = []
        cast = [c for c in characters if c["id"] in scene.get("characters", [])]
        size_factor = {"wide": 0.38, "medium": 0.55, "close": 0.8}.get(scene.get("framing", "medium"), 0.55)
        for i, char in enumerate(cast):
            ch = int(size[1] * size_factor)
            expr = {"climax": "surprised", "resolution": "smile"}.get(scene.get("beat", ""), "neutral")
            closed = paint_character(char, ch, style=style, expression=expr)
            opened = paint_character(char, ch, style=style, expression=expr, mouth_open=True)
            x = 0.5 if len(cast) == 1 else 0.36 + 0.28 * i
            sprites.append(Sprite(char["id"], closed, opened, x=x, y=0.92 if scene.get("framing") == "close" else 0.86))
        return Keyframe(bg, sprites, self.id, scene.get("seed", 0))


class DiffusersImageGenerator:
    """Text-to-image with an open model (SD 1.5 or FLUX schnell) via Diffusers."""
    kind = "diffusion"

    def __init__(self, model_id: str = "sd-1.5"):
        self.id = model_id
        self._pipe = None

    def available(self) -> bool:
        spec = get_model(self.id)
        return bool(spec and status_for(spec)["runnable"])

    def _load(self):
        if self._pipe is None:
            import torch  # noqa: PLC0415 — optional dependency
            from diffusers import AutoPipelineForText2Image  # noqa: PLC0415

            spec = get_model(self.id)
            path = weights_path(spec) if spec else None
            if path is None:
                raise RuntimeError(f"{self.id} weights are not installed")
            device = "cuda" if torch.cuda.is_available() else "cpu"
            dtype = torch.float16 if device == "cuda" else torch.float32
            self._pipe = AutoPipelineForText2Image.from_pretrained(str(path), torch_dtype=dtype).to(device)
        return self._pipe

    def keyframe(self, scene: dict[str, Any], characters: list[dict[str, Any]], *, size: tuple[int, int],
                 style: str, overscan: float = 1.0) -> Keyframe:
        import torch  # noqa: PLC0415

        pipe = self._load()
        w = (int(size[0] * overscan) // 64) * 64
        h = (int(size[1] * overscan) // 64) * 64
        gen = torch.Generator(device=pipe.device).manual_seed(int(scene.get("seed", 0)))
        image = pipe(prompt=scene["prompt"], negative_prompt=scene.get("negative_prompt"),
                     width=w, height=h, generator=gen, num_inference_steps=25).images[0]
        return Keyframe(image.convert("RGB"), [], self.id, scene.get("seed", 0))


class DiffusersVideoGenerator:
    """Text-to-video with Wan2.1 (Apache-2.0) via Diffusers on a GPU worker."""
    kind = "diffusion-video"

    def __init__(self, model_id: str = "wan2.1-t2v-1.3b"):
        self.id = model_id
        self._pipe = None

    def available(self) -> bool:
        spec = get_model(self.id)
        return bool(spec and status_for(spec)["runnable"])

    def frames(self, scene: dict[str, Any], *, size: tuple[int, int], fps: int = 16) -> list[Image.Image]:
        import torch  # noqa: PLC0415
        from diffusers import WanPipeline  # noqa: PLC0415

        if self._pipe is None:
            spec = get_model(self.id)
            path = weights_path(spec) if spec else None
            if path is None:
                raise RuntimeError(f"{self.id} weights are not installed")
            self._pipe = WanPipeline.from_pretrained(str(path), torch_dtype=torch.bfloat16).to("cuda")
        n = max(5, int(scene["duration"] * fps) // 4 * 4 + 1)   # Wan wants 4k+1 frames
        gen = torch.Generator(device="cuda").manual_seed(int(scene.get("seed", 0)))
        out = self._pipe(prompt=scene["prompt"], negative_prompt=scene.get("negative_prompt"),
                         height=(size[1] // 16) * 16, width=(size[0] // 16) * 16, num_frames=n,
                         generator=gen).frames[0]
        return [Image.fromarray((np.asarray(f) * 255).astype(np.uint8)) if not isinstance(f, Image.Image) else f for f in out]


def pick_image_generator(prefer: str | None = None):
    """Best runnable keyframe generator; the procedural painter always works."""
    for model_id in ([prefer] if prefer else []) + ["flux.1-schnell", "sd-1.5"]:
        if model_id and model_id != "flow-procedural":
            gen = DiffusersImageGenerator(model_id)
            if gen.available():
                return gen
    return ProceduralGenerator()
