"""Talking animals: Flow's own drawn cast of standing, dressed cartoon animals.

One painter draws every species from a short recipe (ears, face, tail, extras),
so a new animal is one line and a character looks the same in every scene.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any

from PIL import Image, ImageDraw

from app.cinema import looks
from app.cinema.puppets import Pose

RGB = tuple[int, int, int]


@dataclass(frozen=True)
class Species:
    words: str                  # how a story names it, English and Arabic
    fur: str
    belly: str
    ears: str                   # round, point, long, side, big, tuft, none
    face: str                   # muzzle, snout, long, beak, trunk, bill
    tail: str = "none"          # bushy, thin, stub, tuft, feathers
    extra: str = ""             # mane, quills, shell, horns, comb, mask, hump
    size: float = 1.0


SPECIES: dict[str, Species] = {
    "lion": Species(r"lion(?:ess)?|أسد|لبؤة", "#d99b45", "#f3dcab", "round", "muzzle", "tuft", "mane", 1.0),
    "fox": Species(r"fox|ثعلبة?", "#d9662b", "#f7ead9", "point", "snout", "bushy", "", 0.84),
    "wolf": Species(r"wolf|ذئب", "#7c828c", "#d9dce0", "point", "snout", "bushy", "", 0.95),
    "dog": Species(r"dog|puppy|كلب", "#b98550", "#f1dfc4", "side", "muzzle", "thin", "", 0.86),
    "cat": Species(r"cat|kitten|قطة?|هرة", "#e2a04c", "#fbeedb", "point", "muzzle", "thin", "whiskers", 0.76),
    "rabbit": Species(r"rabbit|bunny|hare|أرنبة?", "#cfc6bb", "#fbf7f0", "long", "muzzle", "stub", "teeth", 0.72),
    "mouse": Species(r"mouse|فأرة?", "#a7a3a8", "#eadfe0", "big", "snout", "thin", "whiskers", 0.56),
    "bear": Species(r"bear|دب(?:دوب)?", "#80583a", "#cfa67c", "round", "muzzle", "stub", "", 1.04),
    "monkey": Species(r"monkey|قرد", "#7a5136", "#e4bd94", "big", "muzzle", "thin", "mask", 0.8),
    "elephant": Species(r"elephant|فيل", "#8f98a6", "#c3c9d2", "big", "trunk", "thin", "", 1.08),
    "camel": Species(r"camel|جمل|ناقة", "#c99a5f", "#ecd3a6", "round", "long", "tuft", "hump", 1.06),
    "donkey": Species(r"donkey|حمار", "#8d8783", "#dcd5cc", "long", "long", "tuft", "", 0.95),
    "gazelle": Species(r"gazelle|deer|غزالة?|ظبي", "#c98d54", "#f6e6cd", "side", "snout", "stub", "horns", 0.9),
    "goat": Species(r"goat|ماعز|عنزة?|معزة", "#e6e0d6", "#ffffff", "side", "snout", "stub", "horns", 0.82),
    "hedgehog": Species(r"hedgehog|porcupine|قنفذة?", "#6b5140", "#ecd2ae", "round", "snout", "none", "quills", 0.6),
    "turtle": Species(r"turtle|tortoise|سلحفاة", "#7fa65a", "#e2dba4", "none", "muzzle", "none", "shell", 0.66),
    "owl": Species(r"owl|بومة", "#8a6a4a", "#e9d6b4", "tuft", "beak", "feathers", "discs", 0.7),
    "falcon": Species(r"falcon|eagle|hawk|صقر|نسر|شاهين", "#6d5a48", "#f1e6d2", "none", "beak", "feathers", "", 0.78),
    "crow": Species(r"crow|raven|غراب", "#3a3e4c", "#5b6072", "none", "beak", "feathers", "", 0.66),
    "duck": Species(r"duck|بطة", "#f0d264", "#fdf3c7", "none", "bill", "feathers", "", 0.64),
    "rooster": Species(r"rooster|chicken|hen|ديك|دجاجة", "#efe7dc", "#ffffff", "none", "beak", "feathers", "comb", 0.68),
}


def species_of(char: dict[str, Any]) -> str | None:
    """The animal this character is, or None for a person.

    An animal is named outright (``species``), in the character's name, or in the
    first words of its looks; "a man with a fox scarf" stays a man.
    """
    named = str(char.get("species") or "").strip().lower()
    if named in SPECIES:
        return named
    if named in ("human", "person", "robot"):
        return None
    looks = " ".join(str(char.get("appearance") or "").replace(",", " , ").split()[:4]).split(" , ")[0]
    if re.search(r"\b(?:man|woman|boy|girl|robot|person)\b|رجل|امرأة|فتاة|ولد|بنت", looks, re.I):
        return None
    for text in (named, str(char.get("name") or ""), looks):
        for key, spec in SPECIES.items():
            if text and re.search(rf"(?<!\w)(?:ال)?(?:{spec.words})(?!\w)", text, re.I):
                return key
    return None


def _rgb(c: str) -> RGB:
    return int(c[1:3], 16), int(c[3:5], 16), int(c[5:7], 16)


def _mix(a: RGB, b: RGB, t: float) -> RGB:
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))  # type: ignore[return-value]


def paint(char: dict[str, Any], species: str, height: int, *, mouth_open: bool = False, expression: str = "neutral",
          blink: bool = False, wave: float = 0.0, pose: Pose | None = None) -> Image.Image:
    """RGBA drawing, ``height`` tall. The palette is fur, belly and clothing; ``wave`` raises the right arm (0..1)."""
    s = SPECIES[species]
    pose = pose or Pose(mouth=float(mouth_open), blink=blink, right=wave)
    blink, wave, mouth_open = pose.blink, pose.right, pose.mouth > 0.12
    # Drawn larger than needed: smooth edges. A big figure needs less of it.
    out_h, H = height, int(height * (2 if height <= 420 else 1.5 if height <= 720 else 1.2))
    W = int(H * 0.62)
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    fur, belly, cloth = (_rgb(c) for c in char["palette"][:3])
    look = str(char.get("look") or "flat")
    line = _mix(fur, (15, 12, 16), 0.45 if look == "soft3d" else 0.78)
    ow = max(2, H // (230 if look == "soft3d" else 150))
    ink, cx = (30, 24, 28), W / 2
    body = H * s.size / 1.08                       # the tallest animal fills the picture
    top = H - body
    r = body * 0.185                               # a big head reads well from far away
    room = {"long": 0.27, "point": 0.09, "tuft": 0.08}.get(s.ears, 0.05) + (0.07 if s.extra in ("mane", "horns", "comb") else 0)
    r *= 1 - max(0.0, room - 0.09) * 0.9
    tall_neck = body * 0.1 if s.extra == "hump" else 0.0
    if tall_neck:
        r *= 0.8
    hy = top + body * room + r
    neck, hip, foot = hy + r * 0.82 + tall_neck, H - body * 0.2, H * 0.985
    half = body * 0.135
    hy += r * pose.nod - body * 0.004 * pose.breath
    half_b = half * (1 + 0.025 * pose.breath)
    bird = s.face in ("beak", "bill")

    def oval(x: float, y: float, rx: float, ry: float, fill: RGB, edge: bool = True) -> None:
        d.ellipse([x - rx, y - ry, x + rx, y + ry], fill=fill, outline=line if edge else None, width=ow if edge else 0)

    def limb(points: list[tuple[float, float]], width: float, fill: RGB) -> None:
        for w, c in ((width + ow * 2, line), (width, fill)):
            d.line(points, fill=c, width=max(1, int(w)), joint="curve")
            for x, y in points:
                d.ellipse([x - w / 2, y - w / 2, x + w / 2, y + w / 2], fill=c)

    # behind the body: tail, shell, hump
    tx, ty = cx - half * 0.7, hip - body * 0.02
    wx, wy = half * 0.3 * pose.tail, half * 0.18 * pose.tail          # the tip swings most
    if s.tail == "bushy":
        limb([(tx, ty), (tx - half * 1.0 + wx * 0.4, ty - body * 0.05), (tx - half * 1.25 + wx, ty - body * 0.17 + wy)], half * 0.75, fur)
        oval(tx - half * 1.25 + wx * 1.2, ty - body * 0.2 + wy, half * 0.36, half * 0.42, belly, False)
    elif s.tail in ("thin", "tuft"):
        limb([(tx, ty), (tx - half * 0.95 + wx * 0.4, ty + body * 0.01), (tx - half * 1.12 + wx * 1.1, ty - body * 0.12 + wy)], half * 0.2, fur)
        if s.tail == "tuft":
            oval(tx - half * 1.12 + wx * 1.15, ty - body * 0.14 + wy, half * 0.27, half * 0.36, _mix(fur, (60, 30, 15), 0.55))
    elif s.tail == "stub":
        oval(tx - half * 0.35, ty + wy * 0.6, half * 0.34, half * 0.34, belly)
    elif s.tail == "feathers":
        for k in (-0.35, 0, 0.35):
            limb([(tx, ty - body * 0.03), (tx - half * 0.95, ty + half * k + wy * 0.7)], half * 0.32, _mix(fur, (0, 0, 0), 0.18))
    if s.extra == "hump":
        oval(cx + half * 0.95, neck + body * 0.05, half * 0.95, half * 1.25, _mix(fur, (90, 60, 34), 0.22))
    if s.extra == "shell":
        oval(cx, (neck + hip) / 2, half * 1.75, (hip - neck) * 0.62, _mix(fur, (90, 60, 30), 0.55))
    if s.extra == "quills":
        for k in range(17):
            a = math.pi * (0.86 + 1.28 * k / 16)
            for ox, oy, rad in ((cx, hy, r * 1.02), (cx, (neck + hip) / 2, half * 1.05)):
                bx, by = ox + math.cos(a) * rad, oy + math.sin(a) * rad
                px, py = ox + math.cos(a) * rad * 1.42, oy + math.sin(a) * rad * 1.42
                n = r * 0.13
                d.polygon([(bx - math.sin(a) * n, by + math.cos(a) * n), (px, py), (bx + math.sin(a) * n, by - math.cos(a) * n)],
                          fill=_mix(fur, (0, 0, 0), 0.25), outline=line)

    # legs, body, clothes
    shoe = _mix(cloth, (30, 26, 34), 0.6)
    leg = (232, 150, 50) if bird else fur
    for side in (-1, 1):
        x = cx + side * half * 0.55
        stride = math.sin(pose.phase + (math.pi if side > 0 else 0.0))
        up = pose.gait * body * 0.05 * max(0.0, math.cos(pose.phase + (math.pi if side > 0 else 0.0)))
        fx = x + pose.gait * half * 0.62 * stride
        limb([(x, hip - body * 0.02), ((x + fx) / 2 + up * 0.5, (hip + foot) / 2 - up * 0.6), (fx, foot - body * 0.03 - up)],
             half * (0.22 if bird else 0.55), leg)
        oval(fx + side * half * 0.12, foot - body * 0.018 - up, half * 0.5, body * 0.022, leg if bird else shoe)
    oval(cx, (neck + hip) / 2 + body * 0.015, half_b * 1.12, (hip - neck) * 0.62, fur)
    oval(cx, (neck + hip) / 2 + body * 0.03, half_b * 0.74, (hip - neck) * 0.48, belly, False)
    dress = str(char.get("outfit") or "")
    vy = neck + body * 0.03
    if re.search(r"apron|مريلة", dress, re.I):
        d.rounded_rectangle([cx - half * 0.72, vy + body * 0.05, cx + half * 0.72, hip + body * 0.02], radius=int(half * 0.25),
                            fill=cloth, outline=line, width=ow)
    elif not re.search(r"scarf|glasses|crown|hat\b|وشاح|نظارة", dress, re.I) or re.search(r"vest|jacket|coat|dress", dress, re.I):
        for side in (-1, 1):                        # an open waistcoat
            d.polygon([(cx + side * half * 0.3, vy), (cx + side * half * 1.02, vy + body * 0.03), (cx + side * half * 1.14, hip - body * 0.03),
                       (cx + side * half * 0.5, hip - body * 0.005)], fill=cloth, outline=line)
    for side in (-1, 1):
        lift = pose.right if side > 0 else pose.left
        sx, sy = cx + side * half * 0.98, neck + body * 0.075
        a = math.radians(68 - 125 * lift)
        ex, ey = sx + side * math.cos(a) * body * 0.13, sy + math.sin(a) * body * 0.13
        limb([(sx, sy), (ex, ey)], half * (0.62 if bird else 0.42), _mix(fur, (0, 0, 0), 0.1 if bird else 0.05))
    if tall_neck:
        limb([(cx, neck + body * 0.02), (cx, hy + r * 0.4)], half * 0.95, fur)
    d.rounded_rectangle([cx - half * 0.85, neck - body * 0.012, cx + half * 0.85, neck + body * 0.035], radius=int(body * 0.02),
                        fill=cloth, outline=line, width=ow)

    # ears and what surrounds the head, which turns: the face slides further than the skull
    cx += r * 0.1 * pose.look
    flick = r * 0.2 * pose.ear
    if s.extra == "mane":
        for k in range(14):
            a = 2 * math.pi * k / 14
            oval(cx + math.cos(a) * r * 1.08, hy + math.sin(a) * r * 1.02, r * 0.42, r * 0.42, _mix(fur, (110, 50, 15), 0.6))
        oval(cx, hy, r * 1.22, r * 1.18, _mix(fur, (110, 50, 15), 0.6), False)
    inner = _mix(belly, (225, 130, 130), 0.45)
    for side in (-1, 1):
        if s.ears == "round":
            oval(cx + side * r * 0.76, hy - r * 0.74, r * 0.31, r * 0.31, fur)
            oval(cx + side * r * 0.76, hy - r * 0.72, r * 0.17, r * 0.17, inner, False)
        elif s.ears == "big":
            k = 1.2 if s.face == "trunk" else 1.0
            oval(cx + side * r * (0.98 + 0.12 * (k - 1)), hy - r * 0.18 * (2 - k), r * 0.46 * k, r * 0.5 * k, fur)
            oval(cx + side * r * (0.98 + 0.12 * (k - 1)), hy - r * 0.16 * (2 - k), r * 0.29 * k, r * 0.33 * k, inner, False)
        elif s.ears in ("point", "tuft"):
            h = 1.62 if s.ears == "point" else 1.42
            d.polygon([(cx + side * r * 0.95, hy - r * 0.3), (cx + side * r * 0.82 + flick, hy - r * h + flick * 0.5), (cx + side * r * 0.2, hy - r * 0.88)],
                      fill=fur, outline=line, width=ow)
            if s.ears == "point":
                d.polygon([(cx + side * r * 0.82, hy - r * 0.55), (cx + side * r * 0.76 + flick, hy - r * 1.32 + flick * 0.5), (cx + side * r * 0.38, hy - r * 0.9)], fill=inner)
        elif s.ears == "long":
            limb([(cx + side * r * 0.42, hy - r * 0.8), (cx + side * r * 0.62 + flick * 1.6 - r * 0.1 * pose.look, hy - r * 2.05 + flick)], r * 0.42, fur)
            limb([(cx + side * r * 0.45, hy - r * 1.0), (cx + side * r * 0.6 + flick * 1.6 - r * 0.1 * pose.look, hy - r * 1.95 + flick)], r * 0.12, inner)
        elif s.ears == "side":
            limb([(cx + side * r * 0.85, hy - r * 0.5), (cx + side * r * 1.22, hy + r * (0.25 if species == "dog" else -0.42) - flick * 1.5)], r * 0.38,
                 _mix(fur, (0, 0, 0), 0.18))
        if s.extra == "horns":
            limb([(cx + side * r * 0.36, hy - r * 0.85), (cx + side * r * 0.52, hy - r * 1.45)], r * 0.13, (92, 76, 62))
    if s.extra == "comb":
        for k in (-0.35, 0, 0.35):
            oval(cx + r * k, hy - r * (1.12 if k else 1.24), r * 0.24, r * 0.28, (206, 52, 46))
    oval(cx, hy, r * 1.04, r, fur)
    if tall_neck:                                       # a camel's woolly forelock
        for k in (-0.34, 0.34, 0.0):
            oval(cx + r * k, hy - r * 0.92, r * 0.27, r * 0.24, _mix(fur, (90, 60, 34), 0.35))
    skull, cx = cx, cx + r * 0.2 * pose.look
    if s.extra == "mask":
        oval(cx, hy + r * 0.12, r * 0.8, r * 0.74, belly, False)
    if s.extra == "discs" or (bird and species == "falcon"):
        for side in (-1, 1):
            oval(cx + side * r * 0.4, hy - r * 0.08, r * 0.43, r * 0.45, belly, False)

    # muzzle, beak or trunk, with a mouth that opens
    my = hy + r * 0.52
    gap = r * 0.3 * pose.mouth
    if s.face in ("muzzle", "snout", "long"):
        rx, ry = {"muzzle": (r * 0.56, r * 0.4), "snout": (r * 0.44, r * 0.44), "long": (r * 0.6, r * 0.52)}[s.face]
        oval(cx, my - r * 0.06, rx, ry, belly, False)
        ny = my - r * (0.24 if s.face == "muzzle" else 0.3)
        if s.face == "long":
            for side in (-1, 1):
                d.ellipse([cx + side * r * 0.22 - r * 0.07, ny - r * 0.05, cx + side * r * 0.22 + r * 0.07, ny + r * 0.09], fill=ink)
        else:
            d.ellipse([cx - r * 0.15, ny - r * 0.1, cx + r * 0.15, ny + r * 0.1], fill=ink)
        if mouth_open:
            d.chord([cx - r * 0.27, my - r * 0.14, cx + r * 0.27, my + r * (0.02 + 0.36 * pose.mouth)], 0, 180, fill=(112, 32, 40), outline=ink, width=ow)
            if pose.mouth > 0.55:
                d.ellipse([cx - r * 0.13, my + r * 0.36 * pose.mouth - r * 0.18, cx + r * 0.13, my + r * 0.36 * pose.mouth - r * 0.03], fill=(222, 112, 112))
        else:
            up = r * (0.13 if expression == "smile" else 0.07)
            for side in (-1, 1):
                x0, x1 = sorted((cx, cx + side * r * 0.3))
                d.arc([x0, my - up * 1.6, x1, my + up * 1.4], 10, 170, fill=ink, width=max(3, int(r * 0.055)))
        if s.extra == "teeth":
            d.rectangle([cx - r * 0.09, my + r * 0.03, cx + r * 0.09, my + r * 0.18], fill=(255, 255, 255), outline=ink, width=max(1, ow // 2))
        if s.extra == "whiskers":
            for side in (-1, 1):
                for k in (-0.1, 0.06):
                    d.line([cx + side * r * 0.45, my - r * 0.1 + r * k, cx + side * r * 1.15, my - r * 0.16 + r * k * 2.4], fill=line, width=max(2, ow))
    elif s.face == "trunk":
        if mouth_open:
            oval(cx, my + r * 0.36, r * 0.24, r * (0.08 + 0.14 * pose.mouth), (112, 32, 40))
        limb([(cx, hy + r * 0.15), (cx + r * 0.05 * pose.tail, my + r * 0.3), (cx + r * (0.32 + 0.12 * pose.tail), my + r * (0.55 - 0.35 * wave))], r * 0.34, fur)
    else:
        amber = (238, 160, 48)
        w, h = (r * 0.27, r * 0.34) if s.face == "beak" else (r * 0.48, r * 0.2)
        by = hy + r * 0.2
        if mouth_open:
            d.polygon([(cx - w * 0.8, by + h * 0.3), (cx + w * 0.8, by + h * 0.3), (cx, by + h + gap)], fill=(150, 60, 40), outline=line, width=ow)
        if s.face == "beak":
            d.polygon([(cx - w, by), (cx + w, by), (cx, by + h)], fill=amber, outline=line, width=ow)
        else:
            d.ellipse([cx - w, by - h * 0.5, cx + w, by + h * 0.75], fill=amber, outline=line, width=ow)

    # eyes and brows
    ey, gapx = hy - r * 0.12, r * 0.4
    er = r * (0.27 if s.extra == "discs" else 0.21) * (1.18 if expression == "surprised" else 1.0)
    old = str(char.get("age") or "") == "elder"
    for side in (-1, 1):
        x = cx + side * gapx
        if blink:
            d.arc([x - er, ey - er * 0.4, x + er, ey + er * 0.7], 10, 170, fill=ink, width=max(3, int(r * 0.07)))
        else:
            d.ellipse([x - er, ey - er * 1.1, x + er, ey + er * 1.1], fill=(255, 255, 252), outline=line, width=ow)
            gx = x + er * 0.3 * pose.look
            d.ellipse([gx - er * 0.6, ey - er * 0.66, gx + er * 0.6, ey + er * 0.72], fill=ink)
            d.ellipse([gx - er * 0.38, ey - er * 0.5, gx - er * 0.02, ey - er * 0.14], fill=(255, 255, 255))
        brow = ey - er * (1.65 if expression == "surprised" else 1.42)
        tilt = r * 0.07 * side * (1 if expression == "determined" else -0.4)
        d.line([x - er * 0.9, brow + tilt, x + er * 0.9, brow - tilt], fill=(228, 224, 216) if old else _mix(fur, (0, 0, 0), 0.6),
               width=max(3, int(r * (0.12 if old else 0.075))))
    if re.search(r"glasses|نظارة", dress, re.I):
        for side in (-1, 1):
            x = cx + side * gapx
            d.ellipse([x - er * 1.4, ey - er * 1.4, x + er * 1.4, ey + er * 1.4], outline=(52, 44, 40), width=max(4, int(r * 0.07)))
        d.line([cx - gapx + er * 1.4, ey, cx + gapx - er * 1.4, ey], fill=(52, 44, 40), width=max(4, int(r * 0.07)))
    cx = skull
    if re.search(r"crown|تاج", dress, re.I):
        cy = hy - r * (1.32 if s.extra == "mane" else 0.98)
        d.polygon([(cx - r * 0.5, cy), (cx - r * 0.58, cy - r * 0.46), (cx - r * 0.24, cy - r * 0.22), (cx, cy - r * 0.56),
                   (cx + r * 0.24, cy - r * 0.22), (cx + r * 0.58, cy - r * 0.46), (cx + r * 0.5, cy)], fill=(244, 196, 62), outline=line, width=ow)
    elif re.search(r"\bhat\b|\bcap\b|قبعة", dress, re.I):
        cy = hy - r * 0.8
        d.ellipse([cx - r * 0.95, cy - r * 0.14, cx + r * 0.95, cy + r * 0.16], fill=cloth, outline=line, width=ow)
        d.rounded_rectangle([cx - r * 0.56, cy - r * 0.62, cx + r * 0.56, cy + r * 0.04], radius=int(r * 0.2), fill=cloth, outline=line, width=ow)
    return looks.finish(img, (int(out_h * 0.62), out_h), line, look)
