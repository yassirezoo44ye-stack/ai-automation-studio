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

import functools
import math
import random
import re
from dataclasses import dataclass, field
from typing import Any, Callable

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from app.cinema import animals, looks, places
from app.cinema.model_lab import get_model, status_for, weights_path
from app.cinema.puppets import Pose, action_of
from app.cinema.scenery import Notes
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
    x: float                      # centre, as a fraction of frame width
    y: float                      # feet, as a fraction of frame height
    scale: float = 1.0
    paint: Callable[[Pose, int], Image.Image] | None = None    # draws the character again in any pose, at any height
    height: int = 0               # the height ``paint`` was asked for
    empty: float = 0.0            # part of that height above the head


@dataclass
class Keyframe:
    background: Image.Image       # RGB, larger than the output frame for camera moves
    sprites: list[Sprite] = field(default_factory=list)
    generator: str = "flow-procedural"
    seed: int = 0
    notes: Notes | None = None    # what the painter drew, so that the scenery can move
    action: str = ""              # what the characters do: walk, push, sing ...
    look: str = "flat"            # drawing style, see looks.py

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
                    expression: str = "neutral", blink: bool = False, wave: float = 0.0,
                    pose: Pose | None = None) -> Image.Image:
    """Draw the same character identically every time (palette + seed fixed)."""
    pose = pose or Pose(mouth=float(mouth_open), blink=blink, right=wave)
    mouth_open = pose.mouth > 0.12
    species = animals.species_of(char)
    if species:
        return animals.paint(char, species, height, expression=expression, pose=pose)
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
        cx += r * 0.25 * pose.look
        d.ellipse([cx - eye_r, body_top + r * 0.35, cx + eye_r, body_top + r * 0.35 + 2 * eye_r],
                  fill=main + (255,), outline=outline, width=ow)
        glow = 0.6 if mouth_open else 0.05 if pose.blink else 0.25
        d.ellipse([cx - eye_r * 0.4, body_top + r * 0.55, cx + eye_r * 0.4, body_top + r * 0.55 + eye_r * 0.8],
                  fill=_mix(main, (255, 255, 255), glow) + (255,))
        cx = w / 2
        d.line([cx, body_top, cx, body_top - r * 0.5], fill=second + (255,), width=max(2, height // 60))
        d.ellipse([cx - r * 0.12, body_top - r * 0.62, cx + r * 0.12, body_top - r * 0.38], fill=main + (255,))
        return img
    return _paint_person(char, height, style=style, expression=expression, pose=pose, rnd=rnd)


_LOOK = {
    "elder": r"elder|\bold\b|wrinkle|white beard|silver|مسن|عجوز|لحية بيضاء",
    "child": r"child|\bboy\b|\bgirl\b|طفل|فتى",
    "beard": r"beard|لحية",
    "moustache": r"moustache|mustache|شارب",
    "long": r"long[^,;]*(?:hair|braid)|braid|ponytail|شعر طويل|ضفيرة|جديلة",
    "curly": r"curly|مجعد",
    "covered": r"headscarf|hijab|turban|under a scarf|حجاب|غترة|عمامة|شيلة",
    "robe": r"\brobe|\bdress|gown|thobe|abaya|ثوب|عباءة|فستان",
    "coat": r"coat|uniform|معطف",
    "iron": r"\biron\b|metal giant|من حديد",
}
_HAIR = ((r"white hair|شعر أبيض", (236, 234, 228)), (r"silver|grey hair|gray hair", (176, 178, 184)),
         (r"blond|أشقر", (214, 176, 96)), (r"red hair|أحمر الشعر", (150, 62, 34)),
         (r"brown hair|بني", (84, 54, 36)))


def _paint_person(char: dict[str, Any], height: int, *, style: str, expression: str, pose: Pose,
                  rnd: random.Random) -> Image.Image:
    """A simple figure that follows the written description: age, hair, beard, headscarf, coat or robe."""
    out_h, height = height, int(height * (2 if height <= 420 else 1.5))       # drawn larger: smooth edges
    mouth_open, blink = pose.mouth > 0.12, pose.blink
    W = int(height * 0.55)
    text = " ".join(str(char.get(k, "")) for k in ("appearance", "outfit", "gender", "age"))
    has = {k: bool(re.search(p, text, re.I)) for k, p in _LOOK.items()}
    img = Image.new("RGBA", (W, height), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    main, second, light = (_rgb(c) for c in char["palette"][:3])
    line = (20, 20, 28, 255) if style == "anime" else _mix(main, (0, 0, 0), 0.55) + (255,)
    ow = max(2, height // (90 if style == "anime" else 240))
    skin = (196, 140, 104) if rnd.random() > 0.4 else (224, 172, 128)
    grey = has["elder"]
    hair = next((c for pat, c in _HAIR if re.search(pat, text, re.I)), (226, 224, 218) if grey else (74, 54, 50))   # never pure black: it must show against a night sky
    if has["iron"]:                                    # a figure of metal: no skin, no hair
        skin, hair = _mix(main, second, 0.45), _mix(second, (0, 0, 0), 0.35)
    H = height * (0.78 if has["child"] else 1.0)      # a child is shorter, with a larger head
    top = height - H
    head_r = H * (0.125 if has["child"] else 0.098)
    cx, head_cy = W / 2, top + H * 0.03 + head_r * 1.15
    neck, hip, foot = head_cy + head_r * 0.95, top + H * 0.56, height * 0.985
    half = H * (0.15 if has["iron"] else 0.115) * (1 + 0.02 * pose.breath)
    head_cy += head_r * pose.nod * 0.8 - H * 0.003 * pose.breath
    dark = _mix(main, (0, 0, 0), 0.22)

    if has["long"] and not has["covered"]:            # behind the shoulders
        d.rounded_rectangle([cx - head_r * 1.12, head_cy - head_r * 0.3, cx + head_r * 1.12, neck + H * 0.13],
                            radius=int(head_r * 0.6), fill=hair + (255,))
    trousers = _mix(second, (30, 30, 40), 0.55)
    for side in (-1, 1):                              # legs, shoes, arms, hands
        x = cx + side * half * 0.48
        turn = pose.phase + (math.pi if side > 0 else 0.0)
        step, up = pose.gait * half * 0.55 * math.sin(turn), pose.gait * H * 0.035 * max(0.0, math.cos(turn))
        low, wide = foot - H * 0.015 - up, half * 0.36
        d.polygon([(x - wide, hip - H * 0.03), (x + wide, hip - H * 0.03), (x + step + wide, low), (x + step - wide, low)],
                  fill=trousers + (255,), outline=line, width=ow)
        d.ellipse([x + step - half * (0.42 if side > 0 else 0.62), foot - H * 0.03 - up, x + step + half * (0.62 if side > 0 else 0.42), foot - up],
                  fill=(38, 32, 34, 255))
        sx, ex = cx + side * half * 0.95, cx + side * half * 1.4
        lift = (pose.right if side > 0 else pose.left) * H * 0.2
        ex += side * lift * 0.35
        reach = hip - H * 0.05 - lift
        arm = max(4, int(half * 0.5))
        d.line([sx, neck + H * 0.055, ex, reach], fill=dark + (255,), width=arm, joint="curve")
        for px, py in ((sx, neck + H * 0.055), (ex, reach)):
            d.ellipse([px - arm / 2, py - arm / 2, px + arm / 2, py + arm / 2], fill=dark + (255,))
        hand = arm * 0.42
        d.ellipse([ex - hand, reach + arm * 0.2, ex + hand, reach + arm * 0.2 + hand * 2], fill=skin + (255,))
    hem = foot - H * 0.05 if has["robe"] else hip + H * (0.16 if has["coat"] else 0.02)
    flare = 1.35 if has["robe"] else 1.15 if has["coat"] else 1.0
    d.rectangle([cx - head_r * 0.32, neck - head_r * 0.3, cx + head_r * 0.32, neck + H * 0.03], fill=_mix(skin, (0, 0, 0), 0.12) + (255,))
    d.polygon([(cx - half * 0.75, neck + H * 0.012), (cx + half * 0.75, neck + H * 0.012), (cx + half * 1.08, neck + H * 0.05),
               (cx + half * flare, hem), (cx - half * flare, hem), (cx - half * 1.08, neck + H * 0.05)],
              fill=main + (255,), outline=line, width=ow)
    if has["coat"]:
        d.line([cx, neck + H * 0.03, cx, hem], fill=dark + (255,), width=max(2, ow))
        for k in range(3):
            by = neck + H * (0.09 + 0.07 * k)
            d.ellipse([cx + half * 0.16, by, cx + half * 0.32, by + half * 0.16], fill=light + (255,))
    d.rounded_rectangle([cx - half * 0.62, neck - H * 0.004, cx + half * 0.62, neck + H * 0.034], radius=int(H * 0.014),
                        fill=second + (255,))         # scarf or collar: the character's second colour

    cx += head_r * 0.08 * pose.look
    for side in (-1, 1):
        d.ellipse([cx + side * head_r * 0.98 - head_r * 0.16, head_cy - head_r * 0.12, cx + side * head_r * 0.98 + head_r * 0.16,
                   head_cy + head_r * 0.24], fill=skin + (255,))
    d.ellipse([cx - head_r, head_cy - head_r * 1.08, cx + head_r, head_cy + head_r * 1.08], fill=skin + (255,), outline=line, width=ow)
    if has["beard"]:
        d.chord([cx - head_r * 0.97, head_cy - head_r * 0.75, cx + head_r * 0.97, head_cy + head_r * 1.3], 12, 168, fill=hair + (255,))
    my = head_cy + head_r * 0.52
    if has["beard"] or has["moustache"]:
        d.ellipse([cx - head_r * 0.44, my - head_r * 0.24, cx + head_r * 0.44, my - head_r * 0.02], fill=hair + (255,))
    if has["covered"]:
        d.chord([cx - head_r * 1.16, head_cy - head_r * 1.25, cx + head_r * 1.16, head_cy + head_r * 0.62], 180, 360, fill=second + (255,))
        for side in (-1, 1):
            d.polygon([(cx + side * head_r * 1.16, head_cy - head_r * 0.35), (cx + side * head_r * 0.82, head_cy - head_r * 0.35),
                       (cx + side * head_r * 0.9, neck + H * 0.05), (cx + side * head_r * 1.3, neck + H * 0.05)], fill=second + (255,))
    else:
        d.chord([cx - head_r * 1.08, head_cy - head_r * 1.2, cx + head_r * 1.08, head_cy + head_r * 0.42], 180, 360, fill=hair + (255,))
        if has["curly"]:
            for k in range(7):
                a = math.pi * (1.05 + 0.15 * k)
                hx, hy = cx + math.cos(a) * head_r, head_cy - head_r * 0.15 + math.sin(a) * head_r
                d.ellipse([hx - head_r * 0.27, hy - head_r * 0.27, hx + head_r * 0.27, hy + head_r * 0.27], fill=hair + (255,))
    if has["iron"]:                                    # one lamp for a face
        for k, colour in ((0.52, _mix(light, (0, 0, 0), 0.55)), (0.4, light), (0.2 if not mouth_open else 0.3, (255, 250, 225))):
            d.ellipse([cx - head_r * k, head_cy - head_r * (k - 0.1), cx + head_r * k, head_cy + head_r * (k + 0.1)], fill=colour + (255,))
        for by in (neck + H * 0.1, neck + H * 0.24):
            for k in (-0.75, -0.25, 0.25, 0.75):
                d.ellipse([cx + half * k - H * 0.007, by, cx + half * k + H * 0.007, by + H * 0.014], fill=dark + (255,))
        return looks.finish(img, (int(out_h * 0.55), out_h), line, str(char.get("look") or "flat"))
    cx += head_r * 0.16 * pose.look                    # the face turns further than the head
    brow = {"surprised": -0.12, "smile": -0.03}.get(expression, 0.0)
    for side in (-1, 1):
        ex, ey = cx + side * head_r * 0.38, head_cy + head_r * 0.06
        ew, eh = head_r * 0.2, head_r * (0.2 if expression == "surprised" else 0.14)
        if blink:
            d.arc([ex - ew, ey - eh, ex + ew, ey + eh * 0.6], 15, 165, fill=(30, 22, 22, 255), width=max(3, int(head_r * 0.06)))
        else:
            d.ellipse([ex - ew, ey - eh, ex + ew, ey + eh], fill=(250, 250, 246, 255))
            gx = ex + ew * 0.3 * pose.look
            d.ellipse([gx - eh * 0.75, ey - eh * 0.8, gx + eh * 0.75, ey + eh * 0.8], fill=(30, 22, 22, 255))
        by = ey - head_r * (0.3 - brow)
        d.line([ex - ew, by, ex + ew, by], fill=_mix(hair, (0, 0, 0), 0.25) + (255,), width=max(2, int(head_r * 0.08)))
    d.line([cx, head_cy + head_r * 0.12, cx - head_r * 0.07, head_cy + head_r * 0.3], fill=_mix(skin, (0, 0, 0), 0.25) + (255,), width=max(2, int(head_r * 0.05)))
    lip = (120, 48, 44, 255)
    if mouth_open:
        d.ellipse([cx - head_r * 0.2, my - head_r * 0.04, cx + head_r * 0.2, my + head_r * (0.04 + 0.22 * pose.mouth)], fill=(90, 30, 30, 255))
    elif expression == "smile":
        d.arc([cx - head_r * 0.3, my - head_r * 0.22, cx + head_r * 0.3, my + head_r * 0.18], 20, 160, fill=lip, width=max(3, int(head_r * 0.08)))
    else:
        d.line([cx - head_r * 0.2, my + head_r * 0.06, cx + head_r * 0.2, my + head_r * 0.06], fill=lip, width=max(3, int(head_r * 0.07)))
    return looks.finish(img, (int(out_h * 0.55), out_h), line, str(char.get("look") or "flat"))


def character_sheet(char: dict[str, Any], *, style: str = "cinematic", height: int = 360) -> Image.Image:
    """Reference sheet: one pose per expression, used as the visual memory."""
    poses = [paint_character(char, height, style=style, expression=e) for e in char["expressions"]]
    sheet = Image.new("RGB", (sum(p.width for p in poses) + 20 * (len(poses) + 1), height + 40), (240, 240, 236))
    x = 20
    for p in poses:
        sheet.paste(p, (x, 20), p)
        x += p.width + 20
    return sheet


def _paint_pose(char: dict[str, Any], style: str, expression: str, pose: Pose, height: int) -> Image.Image:
    return paint_character(char, height, style=style, expression=expression, pose=pose)


# ── Background painter ───────────────────────────────────────────────────────

ELEMENT_WORDS = {
    "lighthouse": r"lighthouse|فنار|منارة",
    "boat": r"boat|ship|قارب|سفينة",
    "palm": r"palm|نخل",
    "lantern": r"lantern|فانوس",
    "pot": r"cooking pot|cauldron|قدر كبير|قدر الطبخ",
    "jar": r"honey jar|جرة عسل|جرار العسل",
    "rock": r"boulder|صخرة كبيرة|صخرة ضخمة",
    "stage": r"\bstage\b|مسرح",
    "river": r"flowing river|الماء يجري",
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
    defaults = {"lighthouse": 0.78, "boat": 0.2, "palm": 0.12, "lantern": 0.62, "pot": 0.5, "jar": 0.5, "rock": 0.5, "stage": 0.5, "river": 0.5}
    return [{"kind": k, "x": defaults[k], "scale": 1.0, "on": lit}
            for k, pat in ELEMENT_WORDS.items() if re.search(pat, text, re.I)]


def _draw_element(d: ImageDraw.ImageDraw, el: dict[str, Any], W: int, H: int, horizon: float, rnd: random.Random) -> None:
    x = el["x"] * W
    k = el["scale"]
    base = H * 0.8
    if el["kind"] == "pot":
        d.polygon([(x - W * 0.05, base), (x, base - H * 0.05), (x + W * 0.05, base)], fill=(226, 112, 40, 255))
        d.pieslice([x - W * 0.07, base - H * 0.22, x + W * 0.07, base - H * 0.01], 0, 180, fill=(52, 52, 60, 255))
        d.ellipse([x - W * 0.075, base - H * 0.14, x + W * 0.075, base - H * 0.09], fill=(196, 126, 60, 255), outline=(38, 38, 46, 255), width=5)
        return
    if el["kind"] == "jar":
        d.rounded_rectangle([x - W * 0.028, base - H * 0.12, x + W * 0.028, base], radius=int(W * 0.012), fill=(236, 168, 44, 255),
                            outline=(120, 76, 20, 255), width=4)
        d.rectangle([x - W * 0.03, base - H * 0.14, x + W * 0.03, base - H * 0.115], fill=(150, 96, 48, 255))
        return
    if el["kind"] == "rock":
        d.polygon([(x - W * 0.12, base), (x - W * 0.1, base - H * 0.16), (x - W * 0.03, base - H * 0.25), (x + W * 0.06, base - H * 0.22),
                   (x + W * 0.12, base - H * 0.08), (x + W * 0.13, base)], fill=(122, 122, 128, 255), outline=(84, 84, 92, 255), width=3)
        d.polygon([(x - W * 0.1, base - H * 0.16), (x - W * 0.03, base - H * 0.25), (x + W * 0.06, base - H * 0.22), (x - W * 0.01, base - H * 0.15)], fill=(164, 164, 170, 255))
        d.polygon([(x + W * 0.06, base - H * 0.22), (x + W * 0.12, base - H * 0.08), (x + W * 0.13, base), (x + W * 0.04, base), (x - W * 0.01, base - H * 0.15)], fill=(94, 94, 104, 255))
        return
    if el["kind"] == "river":
        far = [(W * k / 24, H * (0.7 + 0.01 * math.sin(k * 0.9))) for k in range(25)]
        near = [(px, py + H * 0.085) for px, py in reversed(far)]
        d.polygon([*far, *near], fill=(62, 142, 204, 255))
        for _ in range(26):
            rx, ry = rnd.uniform(0, W), rnd.uniform(H * 0.72, H * 0.765)
            d.line([rx, ry, rx + W * 0.04, ry], fill=(100, 170, 220, 255), width=max(2, H // 300))
        return
    if el["kind"] == "stage":
        d.rectangle([W * 0.12, base - H * 0.02, W * 0.88, H], fill=(128, 78, 46, 255))
        for k in range(12):
            d.line([W * (0.12 + 0.0633 * k), base - H * 0.02, W * (0.12 + 0.0633 * k), H], fill=(96, 56, 34, 255), width=4)
        for side in (0, 1):
            d.rectangle([W * (0.12 + 0.68 * side), H * 0.12, W * (0.2 + 0.68 * side), base], fill=(168, 44, 48, 255))
        d.rectangle([W * 0.12, H * 0.1, W * 0.88, H * 0.17], fill=(142, 34, 40, 255))
        return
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
        y = horizon + H * 0.095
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
    place = places.kind_of(p)
    if place:
        return place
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
        look = str(scene.get("look") or "flat")
        place = str(scene.get("place") or "")
        kind = place if place in places.PLACES else _terrain_kind(scene.get("prompt", ""))
        notes = Notes(kind, lighting, horizon, elements=scene_elements(scene))
        if lighting in ("night", "dusk"):
            for _ in range(int(W * H / 9000)):
                sx, sy = rnd.random() * W, rnd.random() * horizon * 0.9
                b = rnd.randint(150, 255)
                d.point((sx, sy), fill=(b, b, b, 255))
                notes.stars.append((sx, sy))
            mx, my, mr = W * 0.6, H * 0.18, H * 0.06
            d.ellipse([mx - mr, my - mr, mx + mr, my + mr], fill=(245, 240, 220, 255))
            notes.stars = [s for s in notes.stars if math.hypot(s[0] - mx, s[1] - my) > mr * 1.1]
        else:
            sx = W * (0.25 if lighting == "dawn" else 0.7)
            sy = horizon * (0.85 if lighting in ("dawn", "golden") else 0.3)
            for k, alpha in ((3.0, 30), (2.0, 50), (1.0, 255)):
                r = H * 0.05 * k
                d.ellipse([sx - r, sy - r, sx + r, sy + r], fill=(255, 236, 180, alpha))
        open_sky = np.asarray(bg).copy()
        painted = kind in ("mountains", "oldtown", "farm", "oasis", "snow") or (kind == "forest" and look != "flat")
        if painted:
            bg = places.paint(bg, kind, lighting, notes, int(scene.get("seed", 0)))
            d = ImageDraw.Draw(bg, "RGBA")
        for layer in range(0 if painted else 3):   # far → near, each darker: gives the depth model clear cues
            t = layer / 2
            base_y = horizon + (H - horizon) * 0.25 * layer
            if kind == "sea" and layer == 2:          # the shore, where people stand
                sand = _mix(_mix(bottom, (214, 178, 124), 0.65), (40, 30, 30), 0.5 if lighting in ("night", "dusk") else 0.12)
                edge = [(W * k / 40, H * (0.765 + 0.008 * math.sin(k * 0.8))) for k in range(41)]
                d.polygon([*edge, (W, H), (0, H)], fill=sand + (255,))
                d.line(edge, fill=(236, 244, 250, 170), width=max(3, H // 160), joint="curve")
                continue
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
            if kind == "forest":
                col = _mix(_mix((96, 158, 84), bottom, 0.35 if lighting in ("night", "dusk") else 0.15), (34, 74, 42), t)
            if kind == "studio":
                col = _mix((70, 70, 70), (25, 25, 25), t)
            pts = [(0, H)]
            amp = H * (0.03 + 0.02 * layer)
            phase = rnd.random() * 6.28
            for xi in range(0, W + 40, 40):
                pts.append((xi, base_y - amp * math.sin(xi / W * (3 + layer) * 3.14 + phase)))
            pts.append((W, H))
            d.polygon(pts, fill=col + (255,))
            if kind == "forest" and layer < 2:
                for k in range(9):
                    tx = W * (k + rnd.uniform(0.2, 0.8)) / 9
                    th = H * rnd.uniform(0.2, 0.32) * (1 + layer * 0.25)
                    ty = base_y + amp * 0.6
                    notes.trees.append((tx, ty, th))
                    leaf = _mix(col, (24, 66, 38), 0.35 + 0.2 * layer)
                    d.rectangle([tx - W * 0.006, ty - th * 0.45, tx + W * 0.006, ty], fill=_mix((104, 72, 46), col, 0.3) + (255,))
                    for ox, oy, rr in ((0, 0.8, 0.3), (-0.2, 0.62, 0.24), (0.2, 0.62, 0.24)):
                        d.ellipse([tx + (ox - rr) * th, ty - (oy + rr) * th, tx + (ox + rr) * th, ty - (oy - rr) * th], fill=leaf + (255,))
        for el in notes.elements:
            _draw_element(d, el, W, H, horizon, rnd)
            if el["kind"] == "palm":
                notes.trees.append((el["x"] * W, horizon + H * 0.04, H * 0.3 * el["scale"]))
        notes.sky = Image.fromarray((np.abs(np.asarray(bg).astype(np.int16) - open_sky).max(axis=2) < 3).astype(np.uint8) * 255)
        del open_sky
        if style == "cinematic":
            bg = bg.filter(ImageFilter.GaussianBlur(radius=0.6))
        sprites = []
        cast = [{**c, "look": look} for c in characters if c["id"] in scene.get("characters", [])]
        size_factor = {"wide": 0.38, "medium": 0.55, "close": 0.8}.get(scene.get("framing", "medium"), 0.55)
        if len(cast) > 1:                  # several people share the frame: nobody is cut
            size_factor = min(size_factor, {2: 0.6, 3: 0.52}.get(len(cast), 0.47))
        spots = {1: (0.5,), 2: (0.34, 0.66), 3: (0.21, 0.5, 0.79)}.get(len(cast), (0.14, 0.38, 0.62, 0.86))
        action = action_of(scene)
        notes.push = action == "push"
        if action == "push" and any(e["kind"] == "rock" for e in notes.elements):
            spots = {1: (0.33,), 2: (0.16, 0.34)}.get(len(cast), spots)       # behind the rock, not in front of it
        for i, char in enumerate(cast[:4]):
            ch = int(size[1] * size_factor)
            if len(cast) == 1 and char.get("species") in animals.SPECIES:
                ch = int(ch / max(0.5, animals.SPECIES[char["species"]].size))       # alone, a mouse fills the picture too
            expr = {"climax": "surprised", "resolution": "smile"}.get(scene.get("beat", ""), "neutral")
            if action == "push":
                expr = "determined"
            paint = functools.partial(_paint_pose, char, style, expr)
            still = paint(Pose(blink=action == "asleep"), ch)
            head = still.getbbox()[1]             # empty space above a small figure is not part of it
            sprites.append(Sprite(char["id"], still.crop((0, head, still.width, still.height)), x=spots[i],
                                  y=0.92 if scene.get("framing") == "close" else 0.86, paint=paint, height=ch, empty=head / ch))
        return Keyframe(bg, sprites, self.id, scene.get("seed", 0), notes, action, look)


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
