"""Original artwork for the Video Factory demo ("The Last Lantern").

Everything is drawn from code (no external images): five background plates
and one character, Noor, a cloaked traveller carrying a lantern. Deterministic
(fixed seed) so the same files — and the same cache keys — come out every run.
"""
from __future__ import annotations

import math
import random
import sys
from pathlib import Path

import cairocffi as cairo

W, H = 1440, 2560          # 9:16 plates, oversized so camera moves stay sharp


def _sky(ctx, stops):
    g = cairo.LinearGradient(0, 0, 0, H)
    for off, rgb in stops:
        g.add_color_stop_rgb(off, *rgb)
    ctx.set_source(g)
    ctx.paint()


def _stars(ctx, rnd, n, top=0.0, bottom=0.55, alpha=1.0):
    for _ in range(n):
        x, y = rnd.uniform(0, W), rnd.uniform(H * top, H * bottom)
        r = rnd.choice([1.2, 1.6, 2.2, 3.0])
        ctx.set_source_rgba(1, 0.97, 0.9, alpha * rnd.uniform(0.35, 1))
        ctx.arc(x, y, r, 0, 2 * math.pi)
        ctx.fill()


def _glow(ctx, x, y, r, rgb, a=0.9):
    g = cairo.RadialGradient(x, y, 0, x, y, r)
    g.add_color_stop_rgba(0, *rgb, a)
    g.add_color_stop_rgba(0.35, *rgb, a * 0.35)
    g.add_color_stop_rgba(1, *rgb, 0)
    ctx.set_source(g)
    ctx.arc(x, y, r, 0, 2 * math.pi)
    ctx.fill()


def _dune(ctx, base, amp, phase, rgb, freq=1.0):
    ctx.move_to(0, H)
    for i in range(0, W + 41, 40):
        y = base + amp * math.sin(i / W * math.pi * 2 * freq + phase) + amp * 0.35 * math.sin(i / W * 9 + phase * 2)
        ctx.line_to(i, y)
    ctx.line_to(W, H)
    ctx.close_path()
    ctx.set_source_rgb(*rgb)
    ctx.fill()


def plate_dunes_dusk(path: Path, rnd):
    s = cairo.ImageSurface(cairo.FORMAT_RGB24, W, H)
    c = cairo.Context(s)
    _sky(c, [(0, (0.10, 0.08, 0.25)), (0.42, (0.45, 0.20, 0.35)), (0.58, (0.95, 0.55, 0.30)),
             (0.66, (1.0, 0.78, 0.45))])
    _stars(c, rnd, 140, 0, 0.35, 0.8)
    _glow(c, W * 0.38, H * 0.62, 380, (1.0, 0.8, 0.45), 0.9)
    c.set_source_rgb(1.0, 0.9, 0.7)
    c.arc(W * 0.38, H * 0.62, 90, 0, 2 * math.pi)
    c.fill()
    _dune(c, H * 0.64, 40, 0.4, (0.55, 0.30, 0.25), 0.7)
    _dune(c, H * 0.70, 60, 1.9, (0.40, 0.21, 0.20), 1.1)
    _dune(c, H * 0.79, 80, 3.1, (0.26, 0.14, 0.15), 0.8)
    s.write_to_png(str(path))


def plate_ruins_night(path: Path, rnd):
    s = cairo.ImageSurface(cairo.FORMAT_RGB24, W, H)
    c = cairo.Context(s)
    _sky(c, [(0, (0.03, 0.04, 0.12)), (0.6, (0.09, 0.12, 0.28)), (0.8, (0.18, 0.20, 0.36))])
    _stars(c, rnd, 380, 0, 0.6)
    _glow(c, W * 0.75, H * 0.2, 260, (0.8, 0.85, 1.0), 0.6)
    c.set_source_rgb(0.92, 0.94, 1.0)
    c.arc(W * 0.75, H * 0.2, 70, 0, 2 * math.pi)
    c.fill()
    _dune(c, H * 0.72, 30, 2.0, (0.10, 0.10, 0.20), 0.6)
    # Ruined arches: original shapes, silhouetted.
    c.set_source_rgb(0.06, 0.06, 0.13)
    for i, (x, w, h, broken) in enumerate([(80, 260, 760, False), (420, 300, 980, True),
                                          (820, 240, 640, False), (1130, 280, 860, True)]):
        top = H * 0.78 - h
        c.rectangle(x, top + w / 2, 46, h - w / 2)
        c.rectangle(x + w - 46, top + w / 2 + (120 if broken else 0), 46, h - w / 2 - (120 if broken else 0))
        c.fill()
        c.set_line_width(46)
        c.arc(x + w / 2, top + w / 2, w / 2 - 23, math.pi, math.pi * (1.55 if broken else 2))
        c.stroke()
    _dune(c, H * 0.8, 50, 0.7, (0.05, 0.05, 0.11), 1.0)
    s.write_to_png(str(path))


def plate_lantern_bokeh(path: Path, rnd):
    s = cairo.ImageSurface(cairo.FORMAT_RGB24, W, H)
    c = cairo.Context(s)
    _sky(c, [(0, (0.06, 0.03, 0.05)), (0.7, (0.16, 0.07, 0.06)), (1, (0.22, 0.10, 0.06))])
    for _ in range(70):
        x, y, r = rnd.uniform(0, W), rnd.uniform(0, H * 0.8), rnd.uniform(40, 150)
        warm = rnd.uniform(0.5, 1)
        c.set_source_rgba(1, 0.55 * warm + 0.2, 0.2 * warm, rnd.uniform(0.06, 0.22))
        c.arc(x, y, r, 0, 2 * math.pi)
        c.fill()
    _dune(c, H * 0.86, 30, 1.0, (0.12, 0.06, 0.05), 0.5)
    s.write_to_png(str(path))


def plate_valley_city(path: Path, rnd):
    s = cairo.ImageSurface(cairo.FORMAT_RGB24, W, H)
    c = cairo.Context(s)
    _sky(c, [(0, (0.02, 0.06, 0.12)), (0.45, (0.05, 0.18, 0.26)), (0.62, (0.25, 0.30, 0.35))])
    _stars(c, rnd, 220, 0, 0.45, 0.8)
    # Far mountains
    c.move_to(0, H * 0.6)
    for i in range(0, W + 1, 60):
        c.line_to(i, H * 0.55 - 120 * abs(math.sin(i / 260 + 1.3)) - 40 * math.sin(i / 70))
    c.line_to(W, H)
    c.line_to(0, H)
    c.close_path()
    c.set_source_rgb(0.05, 0.10, 0.15)
    c.fill()
    # Valley floor with a warm city of small lights
    _dune(c, H * 0.66, 25, 0.2, (0.07, 0.11, 0.15), 0.5)
    _glow(c, W * 0.55, H * 0.70, 520, (1.0, 0.6, 0.25), 0.45)
    for _ in range(900):
        x = rnd.gauss(W * 0.55, W * 0.18)
        y = H * 0.69 + abs(rnd.gauss(0, 55))
        c.set_source_rgba(1, rnd.uniform(0.65, 0.9), rnd.uniform(0.3, 0.5), rnd.uniform(0.5, 1))
        c.arc(x, y, rnd.choice([1.5, 2, 2.6, 3.4]), 0, 2 * math.pi)
        c.fill()
    _dune(c, H * 0.8, 70, 2.4, (0.04, 0.06, 0.09), 0.9)
    s.write_to_png(str(path))


def plate_lantern_sky(path: Path, rnd):
    s = cairo.ImageSurface(cairo.FORMAT_RGB24, W, H)
    c = cairo.Context(s)
    _sky(c, [(0, (0.04, 0.03, 0.12)), (0.55, (0.16, 0.08, 0.22)), (0.75, (0.40, 0.18, 0.22))])
    _stars(c, rnd, 200, 0, 0.6, 0.6)
    for _ in range(140):
        x, y = rnd.uniform(0, W), rnd.uniform(H * 0.03, H * 0.72)
        k = 0.35 + (y / H) * 1.1
        w, h = 26 * k, 36 * k
        _glow(c, x, y, 70 * k, (1.0, 0.65, 0.3), 0.35)
        c.set_source_rgba(1.0, 0.78, 0.45, 0.95)
        c.rectangle(x - w / 2, y - h / 2, w, h)
        c.fill()
    _dune(c, H * 0.8, 50, 1.4, (0.10, 0.05, 0.10), 0.8)
    s.write_to_png(str(path))


def character_noor(path: Path):
    """Noor: cloaked traveller holding a lantern (silhouette with warm rim light)."""
    cw, ch = 640, 1160
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, cw, ch)
    c = cairo.Context(s)
    lx, ly = 470, 560
    _glow(c, lx, ly, 165, (1.0, 0.7, 0.3), 0.55)
    body = (0.17, 0.11, 0.15)
    # Cloak
    c.move_to(250, 300)
    c.curve_to(150, 520, 120, 900, 110, 1150)
    c.line_to(430, 1150)
    c.curve_to(420, 900, 400, 560, 340, 300)
    c.close_path()
    c.set_source_rgb(*body)
    c.fill_preserve()
    c.set_source_rgba(1.0, 0.65, 0.3, 0.55)
    c.set_line_width(6)
    c.stroke()
    # Hood / head
    c.arc(295, 250, 92, 0, 2 * math.pi)
    c.set_source_rgb(*body)
    c.fill()
    c.move_to(210, 250)
    c.curve_to(205, 120, 390, 110, 380, 260)
    c.line_to(350, 330)
    c.line_to(240, 330)
    c.close_path()
    c.fill()
    # Arm reaching to the lantern
    c.set_line_width(46)
    c.set_line_cap(cairo.LINE_CAP_ROUND)
    c.move_to(330, 420)
    c.curve_to(390, 480, 420, 500, lx - 10, ly - 70)
    c.stroke()
    # Lantern
    c.set_line_width(5)
    c.set_source_rgb(0.35, 0.22, 0.12)
    c.arc(lx, ly - 70, 22, math.pi, 0)
    c.stroke()
    c.set_source_rgb(0.30, 0.18, 0.10)
    c.rectangle(lx - 40, ly - 60, 80, 14)
    c.rectangle(lx - 40, ly + 60, 80, 14)
    c.fill()
    g = cairo.RadialGradient(lx, ly + 8, 4, lx, ly + 8, 60)
    g.add_color_stop_rgb(0, 1.0, 0.97, 0.8)
    g.add_color_stop_rgb(1, 1.0, 0.65, 0.2)
    c.set_source(g)
    c.rectangle(lx - 32, ly - 46, 64, 106)
    c.fill()
    s.write_to_png(str(path))


def generate(out_dir: Path) -> dict[str, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    rnd = random.Random(2026)
    files = {
        "dunes_dusk": plate_dunes_dusk, "ruins_night": plate_ruins_night,
        "lantern_bokeh": plate_lantern_bokeh, "valley_city": plate_valley_city,
        "lantern_sky": plate_lantern_sky,
    }
    paths = {}
    for name, fn in files.items():
        paths[name] = out_dir / f"{name}.png"
        fn(paths[name], rnd)
    paths["noor"] = out_dir / "noor.png"
    character_noor(paths["noor"])
    return paths


if __name__ == "__main__":
    for k, v in generate(Path(sys.argv[1] if len(sys.argv) > 1 else "demo_art")).items():
        print(k, v)
