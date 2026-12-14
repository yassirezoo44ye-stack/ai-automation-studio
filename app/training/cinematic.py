"""Render short camera moves from a still photograph."""
from pathlib import Path
import subprocess
from typing import Literal

Motion = Literal["push-in", "pull-out", "pan"]
Orientation = Literal["vertical", "wide"]

DIMENSIONS = {"vertical": (1080, 1920), "wide": (1920, 1080)}


def render_shot(
    source: Path, output: Path, image_format: str,
    motion: Motion, orientation: Orientation, seconds: int,
) -> None:
    width, height = DIMENSIONS[orientation]
    frames = seconds * 30
    progress = f"(1-cos(PI*on/{frames - 1}))/2"
    zoom, horizontal = {
        "push-in": (f"1.02+0.16*{progress}", "0.5"),
        "pull-out": (f"1.18-0.16*{progress}", "0.5"),
        "pan": ("1.18", f"0.1+0.8*{progress}"),
    }[motion]
    filters = (
        f"scale={width * 2}:{height * 2}:force_original_aspect_ratio=increase,"
        f"crop={width * 2}:{height * 2},"
        f"zoompan=z='{zoom}':x='(iw-iw/zoom)*({horizontal})':"
        f"y='(ih-ih/zoom)/2':d={frames}:s={width}x{height}:fps=30,"
        "setsar=1,eq=contrast=1.04:saturation=0.93"
    )
    subprocess.run([
        "ffmpeg", "-nostdin", "-v", "error", "-xerror",
        "-filter_threads", "1", "-protocol_whitelist", "file",
        "-f", image_format, "-threads", "1", "-max_pixels", "24000000", "-i", str(source),
        "-map", "0:v:0", "-an", "-vf", filters, "-frames:v", str(frames),
        "-c:v", "libx264", "-threads", "2", "-preset", "veryfast",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(output),
    ], check=True, timeout=60)
    if not output.stat().st_size:
        raise ValueError("Empty cinematic shot")


def render_sequence(
    shots: list[tuple[Path, str, Motion, int]], output: Path, orientation: Orientation,
) -> None:
    if len(shots) == 1:
        source, image_format, motion, seconds = shots[0]
        render_shot(source, output, image_format, motion, orientation, seconds)
        return

    files = []
    for index, (source, image_format, motion, seconds) in enumerate(shots):
        clip = output.with_name(f"shot-{index}.mp4")
        render_shot(source, clip, image_format, motion, orientation, seconds)
        files.append(f"file {clip.name}\n")

    playlist = output.with_name("shots.txt")
    playlist.write_text("".join(files), encoding="ascii")
    subprocess.run([
        "ffmpeg", "-nostdin", "-v", "error", "-xerror",
        "-protocol_whitelist", "file", "-f", "concat", "-safe", "1",
        "-i", str(playlist), "-map", "0:v:0", "-c", "copy", "-movflags", "+faststart", str(output),
    ], check=True, timeout=20)
