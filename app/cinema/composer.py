"""Video composer: encode scene clips, grade, transitions, captions, export.

Everything here is FFmpeg (LGPL/GPL program, already in Flow's Docker image).
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from app.core.child_env import child_env
from app.cinema.story import LIGHTING

TRANSITION_SECONDS = 0.5
FPS = 24
PREVIEW_X264 = ["-x264-params", "rc-lookahead=10:sync-lookahead=0"]   # fewer frames buffered in memory


def _run(args: list[str], *, timeout: int = 300, stdin=None) -> subprocess.CompletedProcess:
    return subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *args], check=True,
                          timeout=timeout, stdin=stdin, env=child_env())


def probe(path: Path) -> dict[str, Any]:
    out = subprocess.check_output(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json",
                                   str(path)], timeout=30, env=child_env())
    return json.loads(out)


def grade_filter(lighting: str, style: str) -> str:
    g = LIGHTING.get(lighting, LIGHTING["day"])["grade"]
    warm = g["warmth"]
    parts = [
        f"eq=contrast={g['contrast']:.3f}:brightness={g['brightness']:.3f}:saturation=1.08",
        f"colorbalance=rs={warm * 0.3:.3f}:bs={-warm * 0.3:.3f}:rh={warm * 0.15:.3f}:bh={-warm * 0.15:.3f}",
    ]
    if style == "cinematic":
        parts += ["noise=alls=5:allf=t", "vignette=PI/5"]
    elif style == "anime":
        parts += ["unsharp=5:5:0.8"]
    return ",".join(parts)


def encode_clip(frames: Iterable[np.ndarray], size: tuple[int, int], audio: Path | None, out: Path, *,
                fps: int, duration: float, lighting: str, style: str, preview: bool) -> None:
    """Pipe RGB frames into H.264 and mux the scene's audio."""
    w, h = size
    args = ["-threads", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", str(fps), "-i", "pipe:0"]
    if audio:
        args += ["-i", str(audio)]
    args += ["-vf", grade_filter(lighting, style) + ",format=yuv420p",
             "-c:v", "libx264", "-preset", "veryfast" if preview else "medium",
             "-crf", "28" if preview else "20", "-threads", "2", "-t", f"{duration:.3f}"]
    args += PREVIEW_X264 if preview else []
    args += (["-map", "0:v:0", "-map", "1:a:0", "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2"]
             if audio else ["-an"])
    args.append(str(out))
    proc = subprocess.Popen(["ffmpeg", "-nostdin", "-v", "error", "-y", *args], stdin=subprocess.PIPE, env=child_env())
    assert proc.stdin is not None
    try:
        for frame in frames:
            proc.stdin.write(np.ascontiguousarray(frame, dtype=np.uint8).tobytes())
    finally:
        proc.stdin.close()
    if proc.wait(timeout=600) != 0:
        raise RuntimeError(f"encoding failed for {out.name}")


def _ass_time(t: float) -> str:
    t = max(0.0, t)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def _ass_text(text: str) -> str:
    return text.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " ")


def captions_ass(scenes: list[dict[str, Any]], starts: list[float], size: tuple[int, int], path: Path) -> None:
    w, h = size
    font = max(18, int(h * 0.045))
    lines = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {w}", f"PlayResY: {h}", "WrapStyle: 0", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
        "MarginR, MarginV, Encoding",
        f"Style: Default,DejaVu Sans,{font},&H00FFFFFF,&H000000FF,&H00101010,&H80000000,0,0,0,0,100,100,0,0,1,"
        f"{max(2, font // 12)},1,2,{w // 20},{w // 20},{int(h * 0.06)},-1",
        f"Style: Line,DejaVu Sans,{font},&H0088D8FF,&H000000FF,&H00101010,&H80000000,1,0,0,0,100,100,0,0,1,"
        f"{max(2, font // 12)},1,2,{w // 20},{w // 20},{int(h * 0.06)},-1",
        "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for scene, start in zip(scenes, starts):
        items = []
        if scene.get("narration"):
            items.append(("Default", scene["narration"]))
        items += [("Line", f"{d['character']}: {d['line']}") for d in scene.get("dialogue", [])]
        if not items:
            continue
        span = float(scene["duration"]) - TRANSITION_SECONDS
        slot = span / len(items)
        for k, (style, text) in enumerate(items):
            a = start + 0.2 + k * slot
            lines.append(f"Dialogue: 0,{_ass_time(a)},{_ass_time(a + slot - 0.1)},{style},,0,0,0,,{_ass_text(text)}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def assemble(clips: list[Path], scenes: list[dict[str, Any]], size: tuple[int, int], out: Path, *,
             captions: bool = True, upscale_to: tuple[int, int] | None = None, preview: bool = False) -> dict[str, Any]:
    """Join clips with crossfades, burn captions and export an MP4."""
    n = len(clips)
    durs = [float(s["duration"]) for s in scenes]
    td = TRANSITION_SECONDS if n > 1 else 0.0
    inputs: list[str] = []
    for c in clips:
        inputs += ["-threads", "1", "-i", str(c)]   # one decoder thread per clip keeps memory low
    vf, af = [], []
    starts = [0.0]
    v_prev, a_prev = "[0:v]", "[0:a]"
    offset = 0.0
    for i in range(1, n):
        offset += durs[i - 1] - td
        starts.append(offset)
        trans = scenes[i - 1].get("transition", "fade")
        vf.append(f"{v_prev}[{i}:v]xfade=transition={trans}:duration={td}:offset={offset:.3f}[v{i}]")
        af.append(f"{a_prev}[{i}:a]acrossfade=d={td}[a{i}]")
        v_prev, a_prev = f"[v{i}]", f"[a{i}]"
    total = sum(durs) - td * (n - 1)
    post = []
    if captions:
        ass = out.with_suffix(".ass")
        captions_ass(scenes, starts, size, ass)
        post.append(f"ass={ass.as_posix()}")
    if upscale_to and upscale_to != size:
        post.append(f"scale={upscale_to[0]}:{upscale_to[1]}:flags=lanczos,unsharp=5:5:0.6")
    post.append("fade=t=out:st=%.3f:d=0.6,format=yuv420p" % max(0.0, total - 0.6))
    vf.append(f"{v_prev}{','.join(post)}[vout]")
    graph = ";".join(vf + af)
    _run([*inputs, "-filter_complex_threads", "1", "-filter_complex", graph, "-map", "[vout]", "-map", a_prev if n > 1 else "[0:a]",
          "-c:v", "libx264", "-preset", "veryfast" if preview else "medium", "-crf", "26" if preview else "20",
          "-threads", "2", *(PREVIEW_X264 if preview else []), "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart",
          "-t", f"{total:.3f}", str(out)], timeout=900)
    return {"path": str(out), "duration": round(total, 3), "starts": starts}


def decode_check(path: Path) -> bool:
    try:
        _run(["-i", str(path), "-f", "null", "-"], timeout=300)
        return True
    except subprocess.SubprocessError:
        return False


def loudness(path: Path) -> dict[str, float | None]:
    proc = subprocess.run(["ffmpeg", "-nostdin", "-i", str(path), "-af", "volumedetect", "-vn", "-f", "null", "-"],
                          capture_output=True, text=True, timeout=120, env=child_env())
    mean = peak = None
    for line in proc.stderr.splitlines():
        if "mean_volume:" in line:
            mean = float(line.split("mean_volume:")[1].split()[0])
        elif "max_volume:" in line:
            peak = float(line.split("max_volume:")[1].split()[0])
    return {"mean_db": mean, "peak_db": peak}


def sample_frames(path: Path, count: int, size: tuple[int, int]) -> list[np.ndarray]:
    """Decode ``count`` evenly spaced frames at a small size for analysis."""
    info = probe(path)
    dur = float(info["format"]["duration"])
    w, h = size
    frames = []
    for k in range(count):
        t = dur * (k + 0.5) / count
        raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{t:.3f}", "-i", str(path),
                              "-frames:v", "1", "-vf", f"scale={w}:{h}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                             capture_output=True, timeout=60, check=True, env=child_env()).stdout
        if len(raw) == w * h * 3:
            frames.append(np.frombuffer(raw, np.uint8).reshape(h, w, 3))
    return frames
