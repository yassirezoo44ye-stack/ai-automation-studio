"""Flow Cartoon — a vector puppet engine for recurring cartoon characters.

Every character is a rig drawn from a ``look`` (shape, clothes, colours), so it
is identical in every shot and episode. Faces act: brows, eyelids, gaze and
mouth follow the scene's mood and the voice. Runs on a CPU, costs nothing.

Coordinates: the stage is 1000 units high and as wide as the aspect needs.
A character stands with its feet at (0, 0) and is about 600 units tall.
"""
from __future__ import annotations

import math
import random
import re
from pathlib import Path
from typing import Any, Iterator

import cairocffi as cairo
import numpy as np

INK = "#2A2130"
STAGE_H = 1000.0
MARGIN = 0.16          # extra background around the frame for camera moves
FPS = 24

GARMENTS = ("coat", "thobe", "shirt", "collar", "dress")
HAIR = ("short", "curly", "bald", "long", "scarf")
PLACES = ("post_office", "street", "living_room", "dining", "bedroom", "park", "classroom", "letter", "drawing")
TIMES = ("day", "evening", "night")
MOODS: dict[str, dict[str, float]] = {
    # brow: inner end up (+) or down (-); lift: whole brow; smile: mouth corners; lid: how closed
    "neutral": {"brow": 0.0, "lift": 0.0, "smile": 0.15, "lid": 0.08, "eye": 1.0},
    "happy": {"brow": 0.15, "lift": 0.35, "smile": 1.0, "lid": 0.12, "eye": 1.0},
    "sad": {"brow": 0.9, "lift": 0.05, "smile": -0.7, "lid": 0.3, "eye": 0.95},
    "worried": {"brow": 0.7, "lift": 0.4, "smile": -0.35, "lid": 0.0, "eye": 1.05},
    "surprised": {"brow": 0.2, "lift": 1.0, "smile": -0.1, "lid": 0.0, "eye": 1.2},
    "stern": {"brow": -0.7, "lift": -0.2, "smile": -0.3, "lid": 0.2, "eye": 0.95},
    "bored": {"brow": 0.0, "lift": -0.1, "smile": -0.1, "lid": 0.45, "eye": 0.95},
}
# (left hand, right hand, prop, gaze) — hands in rig units, mirrored with the facing.
GESTURES: dict[str, dict[str, Any]] = {
    "idle": {"l": (-98, -200), "r": (98, -200)},
    "talk": {"l": (-98, -205), "r": (112, -300), "sway": 16},
    "explain": {"l": (-112, -290), "r": (112, -300), "sway": 14},
    "letter": {"l": (-36, -285), "r": (40, -285), "prop": "letter", "gaze": (0.0, 0.55)},
    "offer": {"l": (-98, -200), "r": (158, -300), "prop": "envelope"},
    "phone": {"l": (-60, -225), "r": (40, -300), "prop": "phone", "gaze": (0.25, 0.85)},
    "drawing": {"l": (-52, -270), "r": (52, -270), "prop": "drawing"},
    "portrait": {"l": (-52, -270), "r": (52, -270), "prop": "portrait"},
    "heart": {"l": (-98, -200), "r": (6, -315)},
    "wave": {"l": (-98, -200), "r": (138, -430), "sway": 26},
    "reach": {"l": (-98, -200), "r": (165, -270)},
    "write": {"l": (-60, -190), "r": (46, -190), "prop": "pen", "gaze": (0.1, 0.9), "sway": 7},
    "pocket": {"l": (-98, -200), "r": (26, -290), "prop": "old_letter", "gaze": (0.0, 0.7)},
}


# ── Drawing helpers ──────────────────────────────────────────────────────────

def rgb(color: str) -> tuple[float, float, float]:
    c = color.lstrip("#")
    return tuple(int(c[i:i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore[return-value]


def shade(color: str, k: float) -> tuple[float, float, float]:
    """k < 0 darkens, k > 0 lightens."""
    target = 1.0 if k > 0 else 0.0
    return tuple(v + (target - v) * abs(k) for v in rgb(color))  # type: ignore[return-value]


def _src(c, color, alpha: float = 1.0) -> None:
    c.set_source_rgba(*(rgb(color) if isinstance(color, str) else color), alpha)


def _paint(c, fill, ink: float = 5.0, alpha: float = 1.0) -> None:
    _src(c, fill, alpha)
    if ink:
        c.fill_preserve()
        _src(c, INK)
        c.set_line_width(ink)
        c.stroke()
    else:
        c.fill()


def _ellipse(c, x: float, y: float, rx: float, ry: float) -> None:
    c.save()
    c.translate(x, y)
    c.scale(max(rx, 0.01), max(ry, 0.01))
    c.new_sub_path()
    c.arc(0, 0, 1, 0, 2 * math.pi)
    c.restore()


def _round_rect(c, x: float, y: float, w: float, h: float, r: float) -> None:
    r = min(r, w / 2, h / 2)
    c.new_sub_path()
    c.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    c.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    c.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    c.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
    c.close_path()


def _line(c, pts: list[tuple[float, float]], color, width: float) -> None:
    c.move_to(*pts[0])
    for p in pts[1:]:
        c.line_to(*p)
    _src(c, color)
    c.set_line_width(width)
    c.stroke()


def _glow(c, x: float, y: float, r: float, color: str, alpha: float) -> None:
    g = cairo.RadialGradient(x, y, 0, x, y, r)
    g.add_color_stop_rgba(0, *rgb(color), alpha)
    g.add_color_stop_rgba(1, *rgb(color), 0)
    c.set_source(g)
    c.arc(x, y, r, 0, 2 * math.pi)
    c.fill()


# ── Characters ───────────────────────────────────────────────────────────────

def clean_look(raw: dict[str, Any] | None, palette: list[str] | None = None) -> dict[str, Any]:
    """A safe, complete look from untrusted input (an AI writer or a user)."""
    raw = raw if isinstance(raw, dict) else {}
    pal = list(palette or []) + ["#3F7CAC", "#E3A23A", "#F2E9DC"]

    def color(key: str, default: str) -> str:
        v = str(raw.get(key) or "")
        return v if re.fullmatch(r"#[0-9a-fA-F]{6}", v) else default

    def pick(key: str, options: tuple[str, ...], default: str) -> str:
        return raw[key] if raw.get(key) in options else default

    return {
        "age": pick("age", ("child", "adult", "elder"), "adult"),
        "garment": pick("garment", GARMENTS, "shirt"),
        "hair": pick("hair", HAIR, "short"),
        "color": color("color", pal[0]), "accent": color("accent", pal[1]),
        "skin": color("skin", "#D9A06B"), "hair_color": color("hair_color", "#2F2430"),
        "cap": bool(raw.get("cap")), "satchel": bool(raw.get("satchel")), "glasses": bool(raw.get("glasses")),
        "mustache": bool(raw.get("mustache")), "slim": bool(raw.get("slim")), "glasses_color": color("glasses_color", INK), "beard": bool(raw.get("beard")),
    }


def _arm(c, shoulder: tuple[float, float], hand: tuple[float, float], side: int, color: str, skin: str, width: float) -> None:
    sx, sy = shoulder
    hx, hy = hand
    reach = 112.0
    dx, dy = hx - sx, hy - sy
    d = max(1.0, math.hypot(dx, dy))
    if d > 2 * reach - 2:
        k = (2 * reach - 2) / d
        hx, hy, d = sx + dx * k, sy + dy * k, 2 * reach - 2
        dx, dy = hx - sx, hy - sy
    bend = math.sqrt(max(0.0, reach ** 2 - (d / 2) ** 2)) * 0.62
    nx, ny = -dy / d, dx / d
    if nx * side < 0:              # elbows point away from the body
        nx, ny = -nx, -ny
    ex, ey = sx + dx / 2 + nx * bend, sy + dy / 2 + ny * bend
    _ellipse(c, hx, hy, width * 0.52, width * 0.52)
    _paint(c, skin)
    for col, w in ((INK, width + 10), (color, width)):
        c.move_to(sx, sy)
        c.curve_to(sx + (ex - sx) * 0.8, sy + (ey - sy) * 0.8, ex + (hx - ex) * 0.2, ey + (hy - ey) * 0.2,
                   hx - (hx - ex) * 0.16, hy - (hy - ey) * 0.16)
        _src(c, col)
        c.set_line_width(w)
        c.stroke()


def _child_drawing(c, progress: float = 1.0) -> None:
    """Salem's crayon picture of his father: every detail, and no face."""
    c.rectangle(-330, -260, 660, 520)
    _paint(c, "#FFF8E7", 9)
    c.set_line_cap(cairo.LINE_CAP_ROUND)
    _ellipse(c, 250, -190, 34, 34)
    _paint(c, "#F5C044", 0)
    for i in range(6):
        a = i * math.pi / 3 + 0.3
        _line(c, [(250 + math.cos(a) * 46, -190 + math.sin(a) * 46), (250 + math.cos(a) * 62, -190 + math.sin(a) * 62)], "#F5C044", 8)
    _line(c, [(-300, 214), (-120, 206), (60, 216), (300, 208)], "#5BA665", 13)
    # the father
    c.move_to(-130, -52)
    c.line_to(-182, 196)
    c.line_to(22, 196)
    c.line_to(-32, -52)
    c.close_path()
    _paint(c, "#A9D3E8", 9)
    _line(c, [(-128, -30), (-214, 60)], INK, 11)
    _line(c, [(-34, -30), (42, 8)], INK, 11)
    _ellipse(c, -80, -128, 70, 76)
    _paint(c, "#FFF8E7", 9)
    if progress >= 1.0:
        _round_rect(c, 26, -66, 50, 84, 9)
        _paint(c, "#23202C", 6)
        _round_rect(c, 34, -56, 34, 62, 5)
        _paint(c, "#7FC8F2", 0)
    # the boy, with a smile
    c.move_to(176, 78)
    c.line_to(150, 200)
    c.line_to(246, 200)
    c.line_to(222, 78)
    c.close_path()
    _paint(c, "#F07C3E", 8)
    _ellipse(c, 199, 34, 42, 44)
    _paint(c, "#FFF8E7", 8)
    for s in (-1, 1):
        _ellipse(c, 199 + s * 15, 26, 5, 6)
        _paint(c, INK, 0)
    c.move_to(180, 46)
    c.curve_to(190, 60, 208, 60, 218, 46)
    _src(c, INK)
    c.set_line_width(6)
    c.stroke()


def _prop(c, prop: str, hands: tuple[tuple[float, float], tuple[float, float]], accent: str, side: int) -> None:
    (lx, ly), (rx, ry) = hands
    c.save()
    if prop == "portrait":
        c.translate((lx + rx) / 2, (ly + ry) / 2 - 30)
        c.scale(0.2, 0.2)
        _child_drawing(c)
    elif prop in ("letter", "drawing"):
        c.translate((lx + rx) / 2, (ly + ry) / 2 - 22)
        w, h = (100, 74) if prop == "letter" else (128, 96)
        c.rectangle(-w / 2, -h / 2, w, h)
        _paint(c, "#FFF8E7", 4)
        if prop == "letter":
            for i in range(4):
                _line(c, [(w * 0.36, -h * 0.27 + i * 13), (-w * (0.34 if i < 3 else 0.02), -h * 0.27 + i * 13)], "#8C7F86", 3)
        else:                      # a child's drawing: a big figure, a small one, and the phone
            for x, s in ((-24, 1.0), (22, 0.62)):
                _ellipse(c, x, 6 - 30 * s, 9 * s + 2, 9 * s + 2)
                _paint(c, "#FFF8E7", 3)
                _line(c, [(x, 8 - 18 * s), (x, 30 - 8 * s)], "#3F7CAC" if s == 1 else "#F07C3E", 5)
                _line(c, [(x - 13 * s, 12 - 6 * s), (x + 13 * s, 12 - 6 * s)], "#3F7CAC" if s == 1 else "#F07C3E", 4)
            c.rectangle(-46, -4, 9, 14)
            _paint(c, INK, 0)
            _ellipse(c, 46, -30, 9, 9)
            _paint(c, "#F5C044", 0)
    elif prop in ("envelope", "old_letter"):
        c.translate(rx + 14 * side, ry - 22)
        c.rotate(-0.12 * side)
        c.rectangle(-46, -30, 92, 60)
        _paint(c, "#FFF3D6" if prop == "envelope" else "#D9C49A", 4)
        _line(c, [(-46, -30), (0, 6), (46, -30)], INK, 4)
        _ellipse(c, 0, 5, 9, 9)
        _paint(c, "#C8452F", 3)
    elif prop == "phone":
        _glow(c, rx, ry - 34, 90, "#9FD8FF", 0.35)
        c.translate(rx - 4 * side, ry - 34)
        c.rotate(-0.18 * side)
        _round_rect(c, -21, -36, 42, 70, 8)
        _paint(c, "#23202C", 4)
        _round_rect(c, -14, -29, 28, 54, 4)
        _paint(c, "#A9DFFF", 0)
    elif prop == "pen":
        c.translate(rx, ry)
        _line(c, [(-14 * side, 22), (18 * side, -34)], INK, 11)
        _line(c, [(-10 * side, 15), (18 * side, -34)], accent, 6)
    c.restore()


def draw_character(c, look: dict[str, Any], pose: dict[str, Any]) -> None:
    """Draw one character with its feet at the origin."""
    child, elder = look["age"] == "child", look["age"] == "elder"
    t = float(pose.get("t", 0.0))
    face = float(pose.get("facing", 0.0))
    side = -1 if face < 0 else 1
    skin, main, accent = look["skin"], look["color"], look["accent"]
    seated = bool(pose.get("seated"))
    walk = float(pose.get("walk", 0.0))
    breathe = math.sin(t * 2.1 + pose.get("phase", 0.0)) * 2.4
    bounce = abs(math.sin(t * 6.6)) * 9 * walk
    c.save()
    c.set_line_join(cairo.LINE_JOIN_ROUND)
    c.set_line_cap(cairo.LINE_CAP_ROUND)
    if child:
        c.scale(0.66, 0.66)
    elif look["slim"]:
        c.scale(0.94, 1.0)
    # shadow
    if not seated:
        _ellipse(c, 0, 2, 118, 15)
        _paint(c, "#000000", 0, 0.22)
    c.translate(0, -bounce)
    # legs
    if not seated:
        swing = math.sin(t * 6.6) * 34 * walk
        trousers = "#4A4152" if look["garment"] != "thobe" else skin
        for s in (-1, 1):
            foot = s * 36 + s * swing
            lift = max(0.0, s * math.cos(t * 6.6)) * 12 * walk
            _line(c, [(s * 34, -130), (foot, -16 - lift)], INK, 48)
            _line(c, [(s * 34, -130), (foot, -16 - lift)], trousers, 38)
            _round_rect(c, foot - 30 + face * 12, -26 - lift, 64, 28, 14)
            _paint(c, "#3A2B2B")
    c.translate(0, breathe * 0.4)
    # hands
    lh = list(pose["l"])
    rh = list(pose["r"])
    if side < 0:
        lh, rh = [-rh[0], rh[1]], [-lh[0], lh[1]]
    prop_hand = rh if side > 0 else lh
    sway = float(pose.get("sway", 0.0)) * (0.35 + 0.65 * min(1.0, pose.get("energy", 0.0) * 1.6))
    prop_hand[0] += math.sin(t * 5.1) * sway * 0.6
    prop_hand[1] += math.cos(t * 4.3) * sway
    shoulder_w = 74 if not child else 66
    arm_w = 40
    back = lh if side > 0 else rh
    back_side = -side
    front_props = pose.get("prop")
    both = front_props in ("letter", "drawing", "portrait")
    sleeve = main
    if not both:
        _arm(c, (back_side * shoulder_w, -372), tuple(back), back_side, sleeve, skin, arm_w)
    # body
    hem = {"coat": -72, "thobe": -34, "shirt": -112, "collar": -118, "dress": -48}[look["garment"]]
    flare = {"coat": 112, "thobe": 100, "shirt": 86, "collar": 84, "dress": 128}[look["garment"]] + (8 if elder else 0)
    if seated:
        hem = max(hem, -90)
    c.move_to(-shoulder_w - 14, -372)
    c.curve_to(-shoulder_w - 6, -416, -40, -424, 0, -424)
    c.curve_to(40, -424, shoulder_w + 6, -416, shoulder_w + 14, -372)
    c.curve_to(shoulder_w + 26, -270, flare, -190, flare, hem)
    c.curve_to(flare * 0.5, hem + 12, -flare * 0.5, hem + 12, -flare, hem)
    c.curve_to(-flare, -190, -shoulder_w - 26, -270, -shoulder_w - 14, -372)
    c.close_path()
    path = c.copy_path()
    _paint(c, main, 0)
    c.save()
    c.append_path(path)
    c.clip()
    c.rectangle(-side * 170 if side > 0 else 40, -430, 130, 440)   # soft shade on the far side
    _paint(c, shade(main, -0.16), 0)
    cx = face * 12
    if look["garment"] == "coat":
        _line(c, [(cx, -420), (cx, hem + 14)], shade(main, -0.38), 5)
        for y in (-320, -255, -190):
            _ellipse(c, cx + 18, y, 7.5, 7.5)
            _paint(c, accent, 3)
        c.move_to(cx - 52, -430)
        c.line_to(cx, -352)
        c.line_to(cx + 52, -430)
        _paint(c, "#F6EEDD", 4)
    elif look["garment"] == "thobe":
        _line(c, [(cx, -420), (cx, -290)], shade(main, -0.25), 4)
        for y in (-390, -350, -310):
            _ellipse(c, cx, y, 4.5, 4.5)
            _paint(c, shade(main, -0.35), 0)
    elif look["garment"] == "collar":
        _line(c, [(cx, -400), (cx, hem + 14)], shade(main, -0.3), 4)
        for y in (-340, -285, -230, -175):
            _ellipse(c, cx, y, 5, 5)
            _paint(c, shade(main, 0.6), 2.5)
        for s in (-1, 1):
            c.move_to(cx, -388)
            c.line_to(cx + s * 50, -432)
            c.line_to(cx + s * 60, -376)
            c.line_to(cx + s * 26, -350)
            c.close_path()
            _paint(c, shade(main, 0.18), 4)
        _round_rect(c, 26, -318, 38, 40, 6)
        _paint(c, shade(main, -0.08), 3.5)
        _line(c, [(46, -300), (46, -338)], accent, 7)
    elif look["garment"] == "shirt":
        for y in (-300, -240):
            c.rectangle(-140, y, 280, 24)
            _paint(c, accent, 0)
    else:
        c.rectangle(-150, -262, 300, 18)
        _paint(c, accent, 0)
    c.restore()
    c.append_path(path)
    _src(c, INK)
    c.set_line_width(5.5)
    c.stroke()
    if look["satchel"]:
        for col, w in ((INK, 24), (shade(accent, -0.25), 14)):
            c.move_to(side * 62, -408)
            c.line_to(-side * 104, -200)
            _src(c, col)
            c.set_line_width(w)
            c.stroke()
        bx = -side * 128
        _round_rect(c, bx - 56, -212, 112, 90, 14)
        _paint(c, accent)
        c.move_to(bx - 56, -196)
        c.curve_to(bx - 52, -140, bx + 52, -140, bx + 56, -196)
        _paint(c, shade(accent, -0.12))
        c.rectangle(bx - 28, -236, 50, 28)
        _paint(c, "#FFF3D6", 4)
        _ellipse(c, bx, -152, 8, 8)
        _paint(c, "#FFF3D6", 3)
    _head(c, look, pose, face, side)
    if front_props:
        if both:
            _prop(c, front_props, (tuple(lh), tuple(rh)), accent, side)
            _arm(c, (back_side * shoulder_w, -372), tuple(back), back_side, sleeve, skin, arm_w)
        else:
            _prop(c, front_props, (tuple(lh), tuple(prop_hand)), accent, side)
    front = rh if side > 0 else lh
    _arm(c, (side * shoulder_w, -372), tuple(front), side, sleeve, skin, arm_w)
    c.restore()


def _head(c, look: dict[str, Any], pose: dict[str, Any], face: float, side: int) -> None:
    child, elder = look["age"] == "child", look["age"] == "elder"
    skin, hair = look["skin"], look["hair_color"]
    mouth = float(pose.get("mouth", 0.0))
    c.save()
    c.translate(0, -418)
    c.rotate(float(pose.get("tilt", 0.0)))
    k = 1.24 if child else 1.0
    c.scale(k, k)
    c.translate(0, -84)
    rx, ry = 88.0, 92.0
    fx = face * 24
    if look["hair"] == "long":
        _round_rect(c, -rx - 14, -86, 2 * rx + 28, 210, 80)
        _paint(c, hair)
    # neck
    _round_rect(c, -24, 60, 48, 50, 16)
    _paint(c, shade(skin, -0.14), 0)
    # ears
    for s in (-1, 1):
        if look["hair"] != "scarf":
            _ellipse(c, s * (rx - 2) - fx * 0.35, 8, 17, 22)
            _paint(c, skin)
    # face
    c.move_to(-rx, -6)
    c.curve_to(-rx, -118, rx, -118, rx, -6)
    c.curve_to(rx, 62, 48, ry + 4, 0, ry + 4)
    c.curve_to(-48, ry + 4, -rx, 62, -rx, -6)
    c.close_path()
    path = c.copy_path()
    _paint(c, skin, 0)
    c.save()
    c.append_path(path)
    c.clip()
    for s in (-1, 1):
        _ellipse(c, fx + s * 52, 36, 21, 14)
        _paint(c, "#E8745A", 0, 0.32)
    if look["beard"]:
        if look["slim"]:           # a neat, short beard along the jaw
            c.move_to(-rx - 10, 14)
            c.curve_to(-70 + fx * 0.5, 60, -46 + fx, 74, fx, 72)
            c.curve_to(46 + fx, 74, 70 + fx * 0.5, 60, rx + 10, 14)
        else:
            c.move_to(-rx - 10, 4)
            c.curve_to(-58 + fx * 0.6, 34, -44 + fx, 26, fx, 30)
            c.curve_to(44 + fx, 26, 58 + fx * 0.6, 34, rx + 10, 4)
        c.line_to(rx + 10, 120)
        c.line_to(-rx - 10, 120)
        _paint(c, hair, 0)
    c.restore()
    c.append_path(path)
    _src(c, INK)
    c.set_line_width(5.5)
    c.stroke()
    # eyes
    gx, gy = pose.get("gaze", (0.0, 0.0))
    eye = float(pose.get("eye", 1.0))
    lid = min(1.0, float(pose.get("lid", 0.0)) + float(pose.get("blink", 0.0)))
    for s in (-1, 1):
        ex, ey = fx + s * 34, -8.0
        w, h = 20.0 * eye, 25.0 * eye * (1.08 if child else 1.0)
        c.save()
        _ellipse(c, ex, ey, w, h)
        c.clip_preserve()
        _paint(c, "#FFFDF7", 0)
        px, py = ex + gx * 8 + face * 5, ey + gy * 11 + 1
        _ellipse(c, px, py, 11.5, 13.5)
        _paint(c, INK, 0)
        _ellipse(c, px + 4, py - 5, 4, 4.4)
        _paint(c, "#FFFFFF", 0)
        if lid > 0.02:
            c.rectangle(ex - w - 2, ey - h - 2, 2 * w + 4, (2 * h + 4) * lid)
            _paint(c, shade(skin, -0.1), 0)
        c.restore()
        _ellipse(c, ex, ey, w, h)
        _src(c, INK)
        c.set_line_width(4)
        c.stroke()
        if 0.02 < lid:
            y = ey - h + (2 * h) * lid
            half = w * math.sqrt(max(0.0, 1 - ((y - ey) / h) ** 2)) if abs(y - ey) < h else 0
            _line(c, [(ex - max(half, 10), y), (ex + max(half, 10), y)], INK, 5)
        if elder:
            _line(c, [(ex + s * 24, ey + 14), (ex + s * 32, ey + 20)], shade(skin, -0.3), 3)
    if look["glasses"]:
        for s in (-1, 1):
            _ellipse(c, fx + s * 34, -6, 30, 32)
            for col, w in ((INK, 12), (look["glasses_color"], 7)):
                _src(c, col)
                c.set_line_width(w)
                c.stroke_preserve()
            c.new_path()
        _line(c, [(fx - 5, -8), (fx + 5, -8)], INK, 8)
    # mouth (drawn before the moustache)
    smile = float(pose.get("smile", 0.0))
    my = 58.0 if look["mustache"] else 50.0
    mx = fx * 1.05
    if mouth > 0.10:
        w = 19 + 7 * float(pose.get("wide", 0.5))
        h = 5 + 19 * mouth
        c.save()
        _ellipse(c, mx, my, w, h)
        c.clip_preserve()
        _paint(c, "#6B2433", 0)
        c.rectangle(mx - w, my - h, 2 * w, h * 0.5)
        _paint(c, "#FFF8EE", 0)
        _ellipse(c, mx, my + h * 0.9, w * 0.7, h * 0.6)
        _paint(c, "#E2766F", 0)
        c.restore()
        _ellipse(c, mx, my, w, h)
        _src(c, shade(skin, -0.12) if look["beard"] and not look["slim"] else INK)
        c.set_line_width(4)
        c.stroke()
    else:
        c.move_to(mx - 23, my - smile * 6)
        c.curve_to(mx - 10, my + smile * 10, mx + 10, my + smile * 10, mx + 23, my - smile * 6)
        _src(c, shade(skin, -0.12) if look["beard"] and not look["slim"] else INK)
        c.set_line_width(5)
        c.stroke()
    if look["mustache"]:           # the silhouette mark: a wide winged moustache
        lift = mouth * 5
        for s in (-1, 1):
            c.move_to(mx, 26 - lift)
            c.curve_to(mx + s * 34, 14 - lift, mx + s * 62, 34 - lift, mx + s * 84, 8 - lift)
            c.curve_to(mx + s * 82, 52 - lift, mx + s * 34, 62 - lift, mx, 44 - lift)
            c.close_path()
            _paint(c, hair, 4.5)
    # nose
    big = 1.35 if elder else 0.7 if child else 1.0
    _ellipse(c, mx + face * 6, 20, 13 * big, 11 * big)
    _paint(c, shade(skin, -0.08), 4)
    _hair(c, look, face)
    for s in (-1, 1):              # brows last: they carry the mood, so hair never hides them
        ex = fx + s * 34
        by = -45 - 11 * float(pose.get("lift", 0.0)) + (7 if look["cap"] else 0)
        tilt = float(pose.get("brow", 0.0)) * 13
        c.move_to(ex + s * 21, by + tilt * 0.6)
        c.curve_to(ex + s * 8, by - 7, ex - s * 8, by - 5 - tilt * 0.5, ex - s * 19, by + 2 - tilt)
        _src(c, hair)
        c.set_line_width(12 if not child else 8)
        c.stroke()
    c.restore()


def _hair(c, look: dict[str, Any], face: float) -> None:
    hair, kind = look["hair_color"], look["hair"]
    if kind == "curly":
        for i in range(9):
            a = math.pi * (1.04 + i * 0.115)
            _ellipse(c, math.cos(a) * 82, -28 + math.sin(a) * 72, 27, 25)
            _paint(c, hair, 5)
        for i in range(7):
            a = math.pi * (1.1 + i * 0.133)
            _ellipse(c, math.cos(a) * 66, -40 + math.sin(a) * 52, 26, 20)
            _paint(c, hair, 0)
    elif kind in ("short", "long"):
        c.move_to(-91, -4)
        c.curve_to(-104, -132, 104, -132, 91, -4)
        c.curve_to(84, -58, 66 + face * 10, -78, 30 + face * 20, -80)
        c.curve_to(-4 + face * 20, -70, -72, -74, -91, -4)
        c.close_path()
        _paint(c, hair)
    elif kind == "scarf":
        c.move_to(-70, 70)
        c.curve_to(-126, 20, -116, -128, 0, -124)
        c.curve_to(116, -128, 126, 20, 70, 70)
        c.curve_to(60, 118, -60, 118, -70, 70)
        c.close_path()
        c.move_to(-64, 0)
        c.curve_to(-66, 70, -30, 84, 0, 84)
        c.curve_to(30, 84, 66, 70, 64, 0)
        c.curve_to(56, -62, -56, -62, -64, 0)
        c.close_path()
        c.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        _paint(c, look["accent"])
        c.set_fill_rule(cairo.FILL_RULE_WINDING)
    elif not look["cap"]:
        for s in (-1, 1):
            _ellipse(c, s * 86, -8, 13, 26)
            _paint(c, hair, 4)
    if look["cap"]:
        if kind == "bald":
            for s in (-1, 1):
                _ellipse(c, s * 84, -16, 13, 22)
                _paint(c, hair, 4)
        c.move_to(-92, -44)
        c.curve_to(-122, -128, -60, -142, 0, -140)
        c.curve_to(60, -142, 122, -128, 92, -44)
        c.curve_to(50, -62, -50, -62, -92, -44)
        c.close_path()
        _paint(c, look["color"])
        c.move_to(-94, -44)
        c.curve_to(-50, -66, 50, -66, 94, -44)
        c.line_to(92, -64)
        c.curve_to(50, -86, -50, -86, -92, -64)
        c.close_path()
        _paint(c, look["accent"], 4)
        c.move_to(-74 + face * 34, -52)
        c.curve_to(-50 + face * 40, -22, 50 + face * 40, -22, 74 + face * 34, -52)
        c.curve_to(40 + face * 30, -64, -40 + face * 30, -64, -74 + face * 34, -52)
        c.close_path()
        _paint(c, "#2F2B3A")
        c.rectangle(face * 14 - 17, -118, 34, 23)
        _paint(c, "#FFF3D6", 3.5)
        _line(c, [(face * 14 - 17, -118), (face * 14, -104), (face * 14 + 17, -118)], "#C8452F", 3.5)


# ── Places ───────────────────────────────────────────────────────────────────

_ROOM = {"day": ("#F3DDBB", "#C98F5E"), "evening": ("#E9BE92", "#A8704C"), "night": ("#54527E", "#3B3557")}
_SKY = {"day": ("#8FD3F0", "#E6F6F4"), "evening": ("#F28C5E", "#FBD9A0"), "night": ("#1E2350", "#4B4C8A")}


def _vgrad(c, x: float, y: float, w: float, h: float, a: str, b: str) -> None:
    g = cairo.LinearGradient(0, y, 0, y + h)
    g.add_color_stop_rgb(0, *rgb(a))
    g.add_color_stop_rgb(1, *rgb(b))
    c.set_source(g)
    c.rectangle(x, y, w, h)
    c.fill()


def _window(c, x: float, y: float, w: float, h: float, time: str) -> None:
    c.rectangle(x - 10, y - 10, w + 20, h + 20)
    _paint(c, "#FFF3DE" if time != "night" else "#8D86B5")
    _vgrad(c, x, y, w, h, *_SKY[time])
    if time == "night":
        _ellipse(c, x + w * 0.68, y + h * 0.28, 17, 17)
        _paint(c, "#FFF4C9", 0)
    elif time == "day":
        _ellipse(c, x + w * 0.4, y + h * 0.5, 28, 12)
        _paint(c, "#FFFFFF", 0, 0.9)
    _line(c, [(x + w / 2, y), (x + w / 2, y + h)], INK, 5)
    _line(c, [(x, y + h / 2), (x + w, y + h / 2)], INK, 5)
    c.rectangle(x, y, w, h)
    _src(c, INK)
    c.set_line_width(5)
    c.stroke()


def _room(c, x0: float, x1: float, time: str, floor: float = 760) -> None:
    wall, ground = _ROOM[time]
    c.rectangle(x0, -200, x1 - x0, 1400)
    _paint(c, wall, 0)
    x = x0 - x0 % 74
    while x < x1:
        c.rectangle(x, -200, 37, floor + 200)
        _paint(c, shade(wall, 0.10), 0, 0.5)
        x += 74
    c.rectangle(x0, floor, x1 - x0, 500)
    _paint(c, ground, 0)
    for i in range(1, 6):
        _line(c, [(x0, floor + i * i * 9 + 16), (x1, floor + i * i * 9 + 16)], shade(ground, -0.13), 4)
    c.rectangle(x0, floor - 22, x1 - x0, 22)
    _paint(c, shade(wall, 0.35), 4)


def _frame(c, x: float, y: float, w: float, h: float, tint: str) -> None:
    c.rectangle(x, y, w, h)
    _paint(c, "#B07A46")
    c.rectangle(x + 9, y + 9, w - 18, h - 18)
    _paint(c, tint, 3)
    c.move_to(x + 9, y + h - 12)
    c.line_to(x + w * 0.4, y + h * 0.45)
    c.line_to(x + w * 0.62, y + h * 0.7)
    c.line_to(x + w * 0.76, y + h * 0.55)
    c.line_to(x + w - 9, y + h - 12)
    c.close_path()
    _paint(c, shade(tint, -0.3), 0)


def _plant(c, x: float, y: float, k: float = 1.0) -> None:
    for a in (-0.9, -0.45, 0.0, 0.45, 0.9):
        c.save()
        c.translate(x, y - 56 * k)
        c.rotate(a)
        c.move_to(0, 0)
        c.curve_to(-26 * k, -50 * k, -16 * k, -110 * k, 0, -130 * k)
        c.curve_to(16 * k, -110 * k, 26 * k, -50 * k, 0, 0)
        _paint(c, "#4E9B6B" if abs(a) != 0.45 else "#3C8259", 4)
        c.restore()
    c.move_to(x - 34 * k, y - 62 * k)
    c.line_to(x + 34 * k, y - 62 * k)
    c.line_to(x + 25 * k, y)
    c.line_to(x - 25 * k, y)
    c.close_path()
    _paint(c, "#C8654A")


def paint_place(c, place: str, time: str, width: float, seed: int = 0) -> None:
    """The set behind the characters. Drawn once per scene."""
    rnd = random.Random(seed)
    m = max(width, STAGE_H) * MARGIN
    x0, x1, mid = -m, width + m, width / 2
    c.set_line_join(cairo.LINE_JOIN_ROUND)
    c.set_line_cap(cairo.LINE_CAP_ROUND)
    if place in ("street", "park"):
        _vgrad(c, x0, -200, x1 - x0, 1000, *_SKY[time])
        if time == "night":
            for _ in range(60):
                _ellipse(c, rnd.uniform(x0, x1), rnd.uniform(-150, 420), 2.2, 2.2)
                _paint(c, "#FFFFFF", 0, rnd.uniform(0.35, 0.95))
            _glow(c, mid + 130, 150, 190, "#FFF4C9", 0.45)
            _ellipse(c, mid + 130, 150, 48, 48)
            _paint(c, "#FFF4C9", 0)
        else:
            for cx, cy in ((mid - 150, 170), (mid + 170, 250)):
                for dx, r in ((-44, 26), (0, 38), (42, 28)):
                    _ellipse(c, cx + dx, cy, r * 1.3, r)
                    _paint(c, "#FFFFFF", 0, 0.85)
    if place == "street":
        walls = {"day": ("#E9C49A", "#D99B77", "#9FC1B5"), "evening": ("#C98A68", "#A9655A", "#7F8A92"),
                 "night": ("#47437A", "#393768", "#525089")}[time]
        x, i = x0, 0
        while x < x1:
            w, h = rnd.uniform(160, 215), rnd.uniform(330, 500)
            c.rectangle(x, 770 - h, w, h + 10)
            _paint(c, walls[i % 3])
            c.rectangle(x - 8, 770 - h - 14, w + 16, 22)
            _paint(c, shade(walls[i % 3], -0.2))
            for r in range(int((h - 150) // 105)):
                for q in range(2):
                    wx, wy = x + 24 + q * (w - 48) * 0.56, 770 - h + 36 + r * 105
                    lit = time == "night" and rnd.random() < 0.45
                    c.new_sub_path()
                    c.arc(wx + 24, wy + 24, 24, math.pi, 0)
                    c.line_to(wx + 48, wy + 70)
                    c.line_to(wx, wy + 70)
                    c.close_path()
                    _paint(c, "#FFD98A" if lit else "#2B2C55" if time == "night" else "#6FA3B8", 4.5)
            if i % 2 == 0:
                c.new_sub_path()
                c.arc(x + w / 2, 672, 36, math.pi, 0)
                c.line_to(x + w / 2 + 36, 772)
                c.line_to(x + w / 2 - 36, 772)
                c.close_path()
                _paint(c, "#7A4A38")
            x += w
            i += 1
        ground = {"day": "#CDB79A", "evening": "#9C7A6A", "night": "#33325A"}[time]
        c.rectangle(x0, 770, x1 - x0, 500)
        _paint(c, ground, 0)
        _line(c, [(x0, 772), (x1, 772)], INK, 5)
        for _ in range(38):
            _ellipse(c, rnd.uniform(x0, x1), rnd.uniform(795, 1120), rnd.uniform(18, 34), 6)
            _paint(c, shade(ground, -0.14), 0, 0.7)
        lx = mid - width * 0.36
        _line(c, [(lx, 850), (lx, 400)], INK, 20)
        _line(c, [(lx, 850), (lx, 400)], "#4F4A66", 10)
        if time != "day":
            _glow(c, lx, 370, 280, "#FFD27A", 0.6)
            _glow(c, lx, 860, 190, "#FFD27A", 0.28)
        _round_rect(c, lx - 27, 330, 54, 72, 12)
        _paint(c, "#FFE4A0" if time != "day" else "#F5F0E0")
    elif place == "park":
        c.rectangle(x0, 700, x1 - x0, 600)
        _paint(c, {"day": "#8CC77A", "evening": "#9A9A5C", "night": "#2F4F5C"}[time], 0)
        for tx in (x0 + 90, mid - 190, mid + 210, x1 - 80):
            c.rectangle(tx - 14, 520, 28, 230)
            _paint(c, "#7A5238")
            for dx, dy, r in ((-52, 500, 62), (52, 500, 62), (0, 430, 78)):
                _ellipse(c, tx + dx, dy, r, r * 0.92)
                _paint(c, {"day": "#5BA665", "evening": "#8A8A4A", "night": "#284655"}[time])
        _ellipse(c, mid, 980, width * 0.7, 130)
        _paint(c, "#E2CDA0" if time != "night" else "#47506E", 0)
    elif place == "post_office":
        _room(c, x0, x1, time)
        cell, top = 82.0, 60.0
        x = x0 + (mid - x0) % cell - cell
        while x < x1:
            for r in range(6):
                y = top + r * cell
                c.rectangle(x, y, cell, cell)
                _paint(c, "#8A5A3C" if time != "night" else "#6A4A4A")
                c.rectangle(x + 9, y + 9, cell - 18, cell - 12)
                _paint(c, "#4B2F2C", 0)
                for j in range(rnd.randint(0, 4)):
                    c.save()
                    c.translate(x + 20 + j * 11, y + cell - 8)
                    c.rotate(rnd.uniform(-0.12, 0.18))
                    c.rectangle(0, -rnd.uniform(36, 52), 9, 50)
                    _paint(c, rnd.choice(["#FFF3D6", "#E8D3A8", "#F0B9A0", "#C5DCE0"]), 2.5)
                    c.restore()
            x += cell
        c.rectangle(x0, top + 6 * cell, x1 - x0, 24)
        _paint(c, "#6B4230")
        _line(c, [(mid, -200), (mid, 6)], INK, 7)
        _glow(c, mid, 90, 420, "#FFD27A", 0.5 if time != "day" else 0.2)
        c.move_to(mid - 64, 52)
        c.curve_to(mid - 50, -6, mid + 50, -6, mid + 64, 52)
        c.close_path()
        _paint(c, "#C8452F")
        _ellipse(c, mid, 56, 18, 14)
        _paint(c, "#FFF0B8", 4)
    elif place in ("living_room", "dining", "bedroom"):
        _room(c, x0, x1, time)
        if place == "living_room":
            _window(c, mid - width * 0.42, 170, 150, 200, time)
            _frame(c, mid + width * 0.08, 190, 120, 92, "#A9D3CF")
            _frame(c, mid + width * 0.31, 236, 74, 92, "#F2C48D")
            _ellipse(c, mid, 880, 270, 52)
            _paint(c, "#B9504A" if time != "night" else "#6B3A5C", 0)
            _ellipse(c, mid, 880, 216, 37)
            _paint(c, "#E9A25F" if time != "night" else "#8A5A6A", 0)
            sofa = "#5C8D89" if time != "night" else "#41607A"
            _round_rect(c, mid - 250, 540, 330, 200, 44)
            _paint(c, sofa)
            _round_rect(c, mid - 262, 660, 354, 130, 30)
            _paint(c, shade(sofa, 0.12))
            _line(c, [(mid - 86, 674), (mid - 86, 776)], shade(sofa, -0.3), 5)
            lx = mid + 200
            _line(c, [(lx, 800), (lx, 480)], INK, 12)
            _ellipse(c, lx, 802, 42, 10)
            _paint(c, "#4A4152")
            if time != "day":
                _glow(c, lx, 450, 260, "#FFD27A", 0.6)
            c.move_to(lx - 32, 392)
            c.line_to(lx + 32, 392)
            c.line_to(lx + 58, 484)
            c.line_to(lx - 58, 484)
            c.close_path()
            _paint(c, "#FFE4A0")
        elif place == "dining":
            _window(c, mid + width * 0.14, 180, 140, 190, time)
            _frame(c, mid - width * 0.4, 210, 130, 100, "#F2C48D")
            _line(c, [(mid, -200), (mid, 90)], INK, 7)
            _glow(c, mid, 170, 380, "#FFD27A", 0.55 if time != "day" else 0.2)
            c.new_sub_path()
            c.arc(mid, 150, 74, math.pi, 0)
            c.close_path()
            _paint(c, "#3E7C78")
        else:
            _window(c, mid - 70, 160, 170, 200, time)
            for i, col in enumerate(("#F07C3E", "#3F7CAC", "#F5C044")):   # drawings on the wall
                c.save()
                c.translate(mid - width * 0.38 + (i % 2) * 14, 210 + i * 92)
                c.rotate((-0.07, 0.06, -0.03)[i])
                c.rectangle(-36, -30, 72, 60)
                _paint(c, "#FFF8E7", 4)
                _ellipse(c, -12, -6, 9, 9)
                _paint(c, col, 3)
                _line(c, [(-12, 5), (-12, 20)], col, 5)
                _line(c, [(12, 2), (12, 20)], INK, 4)
                c.restore()
            c.rectangle(mid + width * 0.2, 440, 170, 16)
            _paint(c, "#9A6240")
            for i, col in enumerate(("#C8452F", "#3F7CAC", "#F5C044", "#5BA665")):
                c.rectangle(mid + width * 0.2 + 12 + i * 20, 440 - 58 - (i % 2) * 10, 18, 58 + (i % 2) * 10)
                _paint(c, col, 3.5)
    elif place == "classroom":
        _room(c, x0, x1, time)
        c.rectangle(mid - width * 0.44, 130, width * 0.88, 330)
        _paint(c, "#A66B45")
        c.rectangle(mid - width * 0.44 + 14, 144, width * 0.88 - 28, 302)
        _paint(c, "#2F6B57", 4)
        for i, (a, b) in enumerate(((-0.36, 0.30), (-0.36, 0.12), (-0.36, 0.22))):      # chalk marks, not words
            _line(c, [(mid - a * width, 192 + i * 34), (mid - b * width, 192 + i * 34)], "#8FB8A5", 5)
        _ellipse(c, mid - width * 0.3, 222, 34, 34)
        _src(c, "#CFE3D8")
        c.set_line_width(5)
        c.stroke()
        c.rectangle(mid - width * 0.3, 452, width * 0.6, 14)
        _paint(c, "#C98F5E", 4)
        for i in range(3):
            c.rectangle(mid - 60 + i * 34, 444, 24, 8)
            _paint(c, ("#FFFFFF", "#F5C044", "#F0B9A0")[i], 2.5)
        _ellipse(c, mid, 40, 46, 46)                    # four o'clock: the afternoon lesson
        _paint(c, "#FFF8E7", 7)
        _line(c, [(mid, 40), (mid, 10)], INK, 6)
        _line(c, [(mid, 40), (mid + 20, 52)], INK, 7)
        if time == "evening":                           # low sun through a window
            c.move_to(x0, 200)
            c.line_to(x1, 640)
            c.line_to(x1, 860)
            c.line_to(x0, 420)
            c.close_path()
            _paint(c, "#FFD98A", 0, 0.16)
        _plant(c, mid + width * 0.44, 800, 1.1)
    elif place == "drawing":
        _vgrad(c, x0, -200, x1 - x0, 1400, "#B98256", "#8C5A3C")
        for i in range(9):
            _line(c, [(x0, -120 + i * 150), (x1, -112 + i * 150)], "#7A4B32", 5)
        _glow(c, mid, 420, 620, "#FFE0A0", 0.4)
        c.save()
        c.translate(mid, 420)
        c.rotate(-0.03)
        c.scale(min(width * 0.92, 700) / 660, min(width * 0.92, 700) / 660)
        c.rectangle(-318, -246, 660, 520)
        _paint(c, "#000000", 0, 0.25)
        _child_drawing(c)
        c.restore()
        for i, col in enumerate(("#C8452F", "#3F7CAC", "#5BA665", "#F5C044")):
            c.save()
            c.translate(mid - 130 + i * 80, 720 + (i % 2) * 22)
            c.rotate((-0.5, 0.25, -0.15, 0.6)[i])
            _round_rect(c, -9, -52, 18, 92, 5)
            _paint(c, col, 4)
            c.restore()
    elif place == "letter":
        _vgrad(c, x0, -200, x1 - x0, 1400, "#6E4630", "#4A2E28")
        for i in range(9):
            _line(c, [(x0, -120 + i * 150), (x1, -112 + i * 150)], "#3C2422", 5)
        _glow(c, mid, 380, 620, "#FFD27A", 0.38)
        w = min(width * 0.84, 620)
        c.save()
        c.translate(mid, 420)
        c.rotate(-0.025)
        c.rectangle(-w / 2 + 10, -300 + 14, w, 640)
        _paint(c, "#000000", 0, 0.3)
        c.rectangle(-w / 2, -300, w, 640)
        _paint(c, "#FFF6DF")
        for i in range(9):
            _line(c, [(-w / 2 + 24, -214 + i * 62), (w / 2 - 24, -214 + i * 62)], "#CFE0E4", 3)
        c.restore()


def paint_front(c, place: str, time: str, width: float) -> None:
    """Furniture in front of the characters."""
    mid = width / 2
    c.set_line_join(cairo.LINE_JOIN_ROUND)
    if place not in ("dining", "post_office", "bedroom"):
        return
    m = max(width, STAGE_H) * MARGIN
    if place == "post_office":
        c.rectangle(-m, 750, width + 2 * m, 500)
        _paint(c, "#7A4A34")
        c.rectangle(-m, 732, width + 2 * m, 34)
        _paint(c, "#A66B45")
        for x in np.arange(-m + 20, width + m, 150):
            c.rectangle(x, 796, 120, 300)
            _paint(c, "#8C573B", 4)
        for i, col in enumerate(("#FFF3D6", "#E8D3A8", "#F0B9A0", "#FFF3D6")):
            c.rectangle(mid + width * 0.2 + (i % 2) * 7, 716 - i * 14, 96, 16)
            _paint(c, col, 3.5)
        return
    top = 742 if place == "dining" else 700
    half = width * 0.62 if place == "dining" else width * 0.4
    c.rectangle(mid - half + 26, top + 20, 30, 330)
    c.rectangle(mid + half - 56, top + 20, 30, 330)
    _paint(c, "#7A4A34")
    if place == "dining":
        c.rectangle(mid - half, top, half * 2, 96)
        _paint(c, "#F6EEDD" if time != "night" else "#C9C2DA")
        for i in range(int(half * 2 // 50)):
            c.rectangle(mid - half + 12 + i * 50, top + 70, 26, 26)
            _paint(c, "#C8452F", 0, 0.75)
        for px in (mid - half * 0.48, mid + half * 0.48):
            _ellipse(c, px, top + 14, 66, 15)
            _paint(c, "#FFFFFF")
            _ellipse(c, px, top + 9, 38, 9)
            _paint(c, "#E3A23A", 3)
        _round_rect(c, mid - 14, top - 46, 28, 56, 7)
        _paint(c, "#BFE3EE", 4)
    else:
        _round_rect(c, mid - half, top, half * 2, 30, 8)
        _paint(c, "#A66B45")
        c.rectangle(mid - 48, top - 5, 96, 11)
        _paint(c, "#FFF8E7", 3.5)
        for i, col in enumerate(("#F07C3E", "#3F7CAC", "#5BA665")):
            _line(c, [(mid + 90 + i * 14, top), (mid + 84 + i * 18, top - 46)], INK, 11)
            _line(c, [(mid + 90 + i * 14, top), (mid + 84 + i * 18, top - 46)], col, 6)


# ── Acting: what each character does at a moment ─────────────────────────────

_NUM = ("brow", "lift", "smile", "lid", "eye")


def _smooth(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


def _lerp(a, b, k: float):
    if isinstance(a, tuple):
        return tuple(x + (y - x) * k for x, y in zip(a, b))
    return a + (b - a) * k


def _resolved(beat: dict[str, Any]) -> dict[str, Any]:
    g = GESTURES[beat["gesture"]]
    out = {"l": g["l"], "r": g["r"], "prop": g.get("prop"), "sway": g.get("sway", 0.0),
           "gaze": g.get("gaze", (0.0, 0.0)), "facing": beat["facing"], "x": beat["x"], **MOODS[beat["mood"]]}
    return out


def timeline(actor: dict[str, Any], cues: list[dict[str, Any]], turns: list[dict[str, Any]]) -> list[tuple[float, dict[str, Any]]]:
    """(time, beat) for one actor: the opening pose, then every cue at the line it belongs to."""
    beat = {"gesture": actor.get("gesture", "idle"), "mood": actor.get("mood", "neutral"),
            "facing": float(actor.get("facing", 0.0)), "x": float(actor.get("x", 0.5))}
    out = [(-9.0, dict(beat))]
    for cue in cues:
        if cue.get("who") != actor["name"]:
            continue
        k = int(cue.get("line", 0))
        at = (turns[k]["start"] if k < len(turns) else 0.0) + float(cue.get("delay", 0.0))
        beat.update({key: cue[key] for key in ("gesture", "mood", "facing", "x") if key in cue})
        out.append((at, dict(beat)))
    return sorted(out, key=lambda p: p[0])


def pose_at(beats: list[tuple[float, dict[str, Any]]], t: float) -> dict[str, Any]:
    i = max(k for k, (at, _) in enumerate(beats) if at <= t)
    cur = _resolved(beats[i][1])
    if i == 0:
        return {**cur, "walk": 0.0}
    prev = _resolved(beats[i - 1][1])
    age = t - beats[i][0]
    k = _smooth(age / 0.4)
    travel = abs(cur["x"] - prev["x"])
    seconds = max(0.5, travel * 4.2)
    out = {key: _lerp(prev[key], cur[key], k) for key in (*_NUM, "l", "r", "gaze", "sway", "facing")}
    out["prop"] = cur["prop"] if k > 0.5 else prev["prop"]
    out["x"] = _lerp(prev["x"], cur["x"], _smooth(age / seconds))
    out["walk"] = 1.0 if travel > 0.04 and age < seconds * 0.92 else 0.0
    return out


def _blink(t: float, phase: float) -> float:
    cycle = (t + phase) % 3.7
    return 1.0 - abs(cycle - 0.09) / 0.09 if cycle < 0.18 else 0.0


LETTER_LINE = 62.0
FONT = Path(__file__).with_name("assets") / "FlowTajawal-ExtraBold.ttf"


def _font(px: int):
    from PIL import ImageFont, features  # noqa: PLC0415

    engine = ImageFont.Layout.RAQM if features.check("raqm") else ImageFont.Layout.BASIC
    return ImageFont.truetype(str(FONT), px, layout_engine=engine)


def wrap(text: str, font, width: float) -> list[str]:
    lines: list[str] = []
    for word in text.split():
        trial = f"{lines[-1]} {word}" if lines else word
        if lines and font.getlength(trial) <= width:
            lines[-1] = trial
        else:
            lines.append(word)
    return lines


def _text_layer(text: str, k: float, width: float):
    """The handwritten letter as one image: (surface, number of lines)."""
    from PIL import Image, ImageDraw  # noqa: PLC0415

    w = int((min(width * 0.84, 620) - 60) * k)
    font = _font(max(8, int(38 * k)))
    lines = wrap(text, font, w)[:9]
    img = Image.new("RGBA", (w, int(LETTER_LINE * 9 * k)), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for i, line in enumerate(lines):
        d.text((w, int((i + 0.98) * LETTER_LINE * k)), line, font=font, fill=(52, 66, 110, 255), anchor="rs")
    a = np.asarray(img).astype(np.uint16)
    pre = np.dstack([a[:, :, 2 - ch] * a[:, :, 3] // 255 for ch in range(3)] + [a[:, :, 3]]).astype(np.uint8)
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, img.height)
    np.frombuffer(surface.get_data(), np.uint8).reshape(img.height, surface.get_stride())[:, :w * 4] = pre.reshape(img.height, w * 4)
    surface.mark_dirty()
    return surface, len(lines)


def spoken(scene: dict[str, Any]) -> list[dict[str, Any]]:
    """Everything said in a scene, in the order the voice engine says it."""
    first = [{"character": "", "line": scene["narration"]}] if scene.get("narration") else []
    return first + list(scene.get("dialogue", []))


_PLACE_WORDS = (
    ("classroom", r"class|school|teacher|مدرسة|فصل|معلم|أستاذ"), ("post_office", r"post office|مكتب البريد|بريد"), ("dining", r"dinner|dining|meal|kitchen|عشاء|غداء|سفرة|مائدة|مطبخ"),
    ("bedroom", r"bedroom|desk|homework|غرفة نوم|غرفته|غرفتها|واجب"), ("living_room", r"living|sofa|home|house|room|بيت|منزل|صالة|مجلس|غرفة"),
    ("park", r"park|garden|playground|حديقة|ملعب"),
)
_MOOD_WORDS = (("sad", r"sad|lonely|cry|حزن|حزين|وحيد|بكى|تبكي"), ("worried", r"worr|afraid|fear|قلق|خوف|خائف"),
               ("happy", r"happy|joy|smile|hope|سعيد|فرح|ابتسم|أمل"), ("stern", r"ang|غضب|غاضب"),
               ("surprised", r"surpris|shock|دهش|فاجأ|صدم"))


def _match(words, text: str, default: str) -> str:
    return next((name for name, pattern in words if re.search(pattern, text, re.I)), default)


def auto_stage(scene: dict[str, Any], names: list[str]) -> dict[str, Any]:
    """Block a scene that has only a script: a set, the cast's places, and gestures on each line."""
    text = " ".join(str(scene.get(k) or "") for k in ("description", "title", "narration", "mood"))
    mood = _match(_MOOD_WORDS, text, "neutral")
    place = _match(_PLACE_WORDS, text, "street")
    time = "night" if re.search(r"night|ليل", text, re.I) else "evening" if re.search(r"evening|sunset|مساء|غروب", text, re.I) else "day"
    names = names[:3]
    spots = {1: (0.5,), 2: (0.27, 0.74), 3: (0.2, 0.5, 0.8)}.get(len(names), ())
    cast = [{"name": n, "x": x, "scale": 0.9 if len(names) < 3 else 0.72, "mood": mood,
             "facing": 0.0 if x == 0.5 else 0.7 if x < 0.5 else -0.7} for n, x in zip(names, spots)]
    offset = 1 if scene.get("narration") else 0
    cues = []
    for i, line in enumerate(scene.get("dialogue", [])):
        for n in names:
            cues.append({"who": n, "line": i + offset, "gesture": "explain" if n == line["character"] else "idle"})
    return {"place": place, "time": time, "cast": cast, "cues": cues}


# ── Scene renderer ───────────────────────────────────────────────────────────

class CartoonEngine:
    """Draws whole scenes. The pipeline asks for ``frames`` instead of a keyframe."""
    id = "flow-cartoon"

    def __init__(self, scene: dict[str, Any], characters: list[dict[str, Any]], size: tuple[int, int],
                 audio: dict[str, Any] | None = None):
        self.scene, self.size = scene, size
        self.duration = float(scene["duration"])
        self.width = STAGE_H * size[0] / size[1]
        self.k = size[1] / STAGE_H
        stage = scene.get("stage") or {}
        self.place = stage.get("place") if stage.get("place") in PLACES else "street"
        self.time = stage.get("time") if stage.get("time") in TIMES else "day"
        self.turns = (audio or {}).get("turns") or []
        self.env = (audio or {}).get("envelope") or []
        by_name = {ch["name"]: ch for ch in characters}
        cues = stage.get("cues") or []
        self.actors = []
        for n, a in enumerate(stage.get("cast") or []):
            ch = by_name.get(a.get("name"))
            if ch:
                self.actors.append({"id": ch["id"], "look": clean_look(ch.get("look"), ch.get("palette")), "phase": n * 1.7 + 0.8,
                                    "scale": float(a.get("scale", 1.0)), "seated": bool(a.get("seated")),
                                    "y": float(a.get("y", 0.0)), "beats": timeline(a, cues, self.turns)})
        self.back = self._layer(lambda c: paint_place(c, self.place, self.time, self.width, int(scene.get("seed", 0))))
        self.front = self._layer(lambda c: paint_front(c, self.place, self.time, self.width))
        self.words = _text_layer(str(stage.get("text") or ""), self.k, self.width) if self.place == "letter" else None

    def _layer(self, draw):
        m = MARGIN * max(self.width, STAGE_H)
        s = cairo.ImageSurface(cairo.FORMAT_ARGB32, int((self.width + 2 * m) * self.k), int((STAGE_H + 2 * m) * self.k))
        c = cairo.Context(s)
        c.scale(self.k, self.k)
        c.translate(m, m)
        draw(c)
        return s

    def _camera(self, t: float) -> tuple[float, float, float]:
        """(zoom, x, y) of the frame centre; eases to whoever is speaking."""
        u = t / max(self.duration, 0.1)
        move = self.scene.get("camera", "static")
        zoom, x, y = 1.02, self.width / 2, STAGE_H / 2
        if move in ("dolly", "zoom", "close_up"):
            zoom += 0.10 * _smooth(u)
        elif move in ("pan", "tracking"):
            x += (u - 0.5) * 34
            zoom += 0.05
        elif move == "wide":
            zoom += 0.09 * (1 - _smooth(u))
        else:
            zoom += 0.03 * u
        for turn in self.turns:
            focus = float(turn.get("focus", 0.0))
            actor = next((a for a in self.actors if a["id"] == turn["who"]), None)
            if not focus or actor is None:
                continue
            k = _smooth((t - turn["start"] + 0.25) / 0.55) * (1 - _smooth((t - turn["end"] - 0.35) / 0.55))
            if k > 0:
                head = 860 + actor["y"] - 470 * actor["scale"] * (0.72 if actor["look"]["age"] == "child" else 1.0)
                zoom, x, y = (_lerp(zoom, 1 + focus, k), _lerp(x, pose_at(actor["beats"], t)["x"] * self.width, k),
                              _lerp(y, head + 90, k))
        m = MARGIN * max(self.width, STAGE_H) * 0.98
        hw, hh = self.width / 2 / zoom, STAGE_H / 2 / zoom
        return zoom, min(max(x, hw - m), self.width + m - hw), min(max(y, hh - m), STAGE_H + m - hh)

    def frame(self, t: float) -> np.ndarray:
        import cv2  # noqa: PLC0415

        w, h = self.size
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
        c = cairo.Context(surface)
        zoom, cx, cy = self._camera(t)
        c.scale(self.k * zoom, self.k * zoom)
        c.translate(self.width / 2 / zoom - cx, STAGE_H / 2 / zoom - cy)
        self._blit(c, self.back)
        idx = int(t * 25)
        level = self.env[idx] if idx < len(self.env) else 0.0
        speaking = next((x["who"] for x in self.turns if x["start"] <= t < x["end"]), None)
        for a in self.actors:
            pose = pose_at(a["beats"], t)
            talk = level if speaking == a["id"] else 0.0
            pose.update(t=t, phase=a["phase"], mouth=min(1.0, talk * 1.25), wide=0.5 + 0.5 * math.sin(t * 17),
                        blink=_blink(t, a["phase"]), energy=talk, seated=a["seated"],
                        tilt=math.sin(t * 1.3 + a["phase"]) * 0.018 + math.sin(t * 6.1) * 0.03 * talk)
            c.save()
            c.translate(pose["x"] * self.width, 860 + a["y"])
            c.scale(a["scale"], a["scale"])
            draw_character(c, a["look"], pose)
            c.restore()
        if self.words is not None:      # the letter writes itself while it is read
            self._write(c, _smooth(t / max(0.1, self.duration * 0.72)))
        self._blit(c, self.front)
        surface.flush()
        buf = np.frombuffer(surface.get_data(), np.uint8).reshape(h, surface.get_stride() // 4, 4)[:, :w]
        return cv2.cvtColor(buf, cv2.COLOR_BGRA2RGB)

    def _write(self, c, progress: float) -> None:
        layer, lines = self.words
        c.save()
        c.translate(self.width / 2, 420)
        c.rotate(-0.025)
        w = layer.get_width() / self.k
        c.translate(-w / 2, -276)
        done = progress * lines
        for i in range(lines):          # Arabic lines appear from right to left
            part = max(0.0, min(1.0, done - i))
            c.rectangle(w * (1 - part), i * LETTER_LINE + 15, w * part, LETTER_LINE)      # + 15: below the line's dots
        c.clip()
        c.scale(1 / self.k, 1 / self.k)
        c.set_source_surface(layer)
        c.paint()
        c.restore()

    def _blit(self, c, layer) -> None:
        m = MARGIN * max(self.width, STAGE_H)
        c.save()
        c.translate(-m, -m)
        c.scale(1 / self.k, 1 / self.k)
        c.set_source_surface(layer)
        c.get_source().set_filter(cairo.FILTER_BILINEAR)
        c.paint()
        c.restore()

    def frames(self, fps: int = FPS) -> Iterator[np.ndarray]:
        for i in range(max(2, int(round(self.duration * fps)))):
            yield self.frame(i / fps)


def sheet(char: dict[str, Any], height: int = 480):
    """Reference sheet: the same character in four moods."""
    from PIL import Image  # noqa: PLC0415

    look = clean_look(char.get("look"), char.get("palette"))
    k = height / 700
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(1360 * k), height)
    c = cairo.Context(s)
    c.scale(k, k)
    _src(c, "#F4EBDC")
    c.paint()
    for i, (mood, gesture) in enumerate((("neutral", "idle"), ("happy", "wave"), ("surprised", "letter"), ("sad", "heart"))):
        c.save()
        c.translate(180 + i * 335, 670)
        draw_character(c, look, {**pose_at([(-9.0, {"mood": mood, "gesture": gesture, "facing": 0.3, "x": 0})], 0.0), "t": 0.4})
        c.restore()
    s.flush()
    buf = np.frombuffer(s.get_data(), np.uint8).reshape(height, s.get_stride() // 4, 4)[:, :s.get_width()]
    return Image.fromarray(buf[:, :, [2, 1, 0]].copy())
