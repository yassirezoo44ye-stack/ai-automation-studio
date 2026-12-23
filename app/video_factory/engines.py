"""Camera, Motion and Lighting engines for the local renderer.

Each engine turns storyboard fields into FFmpeg filter expressions. They are
pure functions (no I/O) so they are unit-tested directly and reused by any
provider adapter that accepts the same camera vocabulary.
"""
from __future__ import annotations

ENGINE_VERSION = "vf-local-1"

def camera_zoom(move: str, strength: float, seconds: float) -> str:
    """Per-frame zoom factor expression (>= 1.0) for a camera move."""
    s = max(0.1, min(2.0, strength))
    p = f"(0.5-0.5*cos(PI*min(t/{seconds:.3f}\\,1)))"   # eased progress 0→1
    span = 0.22 * s
    if move in ("zoom_in", "dolly_in"):
        return f"(1+{span:.4f}*{p})"
    if move in ("zoom_out", "dolly_out", "wide_shot"):
        return f"({1 + span:.4f}-{span:.4f}*{p})"
    if move == "close_up":
        return f"({1.22 + 0.06 * s:.4f}+0.05*{p})"
    if move == "orbit":
        return f"(1.18+0.05*sin(PI*{p}))"
    if move in ("pan", "tracking", "tilt"):
        return f"{1.18 + 0.06 * s:.4f}"     # zoomed in enough to have room to move
    return "1"


def camera_filter(move: str, strength: float, out_w: int, out_h: int, seconds: float) -> str:
    """Moves a virtual camera over a still plate of exactly out_w x out_h.

    FFmpeg's crop cannot animate its size, so the plate is scaled per frame
    (eval=frame) and a fixed out_w x out_h window is cropped from it.
    """
    s = max(0.1, min(2.0, strength))
    p = f"(0.5-0.5*cos(PI*min(t/{seconds:.3f}\\,1)))"
    z = camera_zoom(move, s, seconds)
    if move in ("pan", "tracking"):
        fx, fy = f"(0.1+0.8*{p})", "0.5"
    elif move == "tilt":
        fx, fy = "0.5", f"(0.1+0.8*{p})"
    elif move == "orbit":
        fx, fy = f"(0.5-0.45*cos(PI*{p}))", f"(0.5+0.1*sin(PI*{p}))"
    else:
        fx, fy = "0.5", "0.5"
    return (f"scale=w='trunc({out_w}*{z}/2)*2':h='trunc({out_h}*{z}/2)*2':eval=frame:flags=bicubic,"
            f"crop={out_w}:{out_h}:x='(iw-ow)*{fx}':y='(ih-oh)*{fy}',setsar=1")


def character_path(motion: str, x_anchor: float, seconds: float, scale: float = 0.45) -> str:
    """Overlay x/y expressions (fractions of free space) for a character layer.

    Large characters (close-ups) extend past the bottom of the frame instead of
    floating above it, so the layer's cut edge is never visible.
    """
    p = f"min(t/{seconds:.3f}\\,1)"
    if motion == "walk_in_left":
        x = f"(-w+(main_w*{x_anchor:.3f}-w/2+w)*(0.5-0.5*cos(PI*{p})))"
    elif motion == "walk_in_right":
        x = f"(main_w-(main_w-(main_w*{x_anchor:.3f}-w/2))*(0.5-0.5*cos(PI*{p})))"
    elif motion == "walk_across":
        x = f"(-w+(main_w+w)*{p})"
    else:
        x = f"(main_w*{x_anchor:.3f}-w/2)"
    base_y = "(main_h-h*0.86)" if scale >= 0.6 else "(main_h-h-main_h*0.06)"
    if motion in ("walk_in_left", "walk_in_right", "walk_across"):
        y = f"({base_y}-abs(sin(t*6.2))*main_h*0.006)"   # footstep bob
    elif motion == "bob":
        y = f"({base_y}-sin(t*2.1)*main_h*0.008)"
    elif motion == "rise":
        y = f"({base_y}+main_h*0.08*(1-{p}))"
    else:
        y = base_y
    return f"x='{x}':y='{y}'"


LIGHTING = {
    # (eq filter, curves preset or "", vignette angle or None)
    "natural": ("eq=contrast=1.02:saturation=1.0", "", None),
    "golden_hour": ("eq=contrast=1.05:saturation=1.18:gamma_r=1.06:gamma_b=0.92", "", "PI/5"),
    "night": ("eq=contrast=1.08:brightness=-0.04:saturation=0.85:gamma_b=1.08", "", "PI/4"),
    "neon": ("eq=contrast=1.12:saturation=1.35", "", "PI/5"),
    "cinematic_teal_orange": ("eq=contrast=1.08:saturation=1.1:gamma_r=1.04:gamma_b=1.05",
                              "curves=r='0/0 0.5/0.52 1/1':b='0/0.04 0.5/0.5 1/0.94'", "PI/5"),
    "low_key": ("eq=contrast=1.18:brightness=-0.06:saturation=0.9", "", "PI/3.5"),
    "high_key": ("eq=contrast=0.95:brightness=0.05:saturation=1.0", "", None),
}


def lighting_chain(lighting: str, flicker: bool) -> str:
    eq, curves, vig = LIGHTING.get(lighting, LIGHTING["natural"])
    parts = [eq]
    if curves:
        parts.append(curves)
    if flicker:
        # Small, irregular brightness changes, evaluated per frame.
        parts.append("eq=brightness='0.035*sin(t*11)+0.02*sin(t*23+1.3)':eval=frame")
    if vig:
        parts.append(f"vignette=angle={vig}")
    return ",".join(parts)


def transition_name(name: str) -> str | None:
    """FFmpeg xfade transition, or None for a hard cut."""
    return None if name == "cut" else name
