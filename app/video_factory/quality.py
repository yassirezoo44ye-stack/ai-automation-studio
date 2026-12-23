"""Quality Engine: objective checks on clips, audio and the final export.

Every check measures the actual file with ffprobe/ffmpeg. A scene that fails
is re-rendered on its own; nothing here regenerates anything.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

from app.video_factory.renderer import RenderError, probe

DURATION_TOLERANCE_S = 0.25
MAX_BLACK_FRACTION = 0.5


def _ffmpeg_stderr(args: list[str], timeout: float = 600) -> str:
    proc = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", *args],
                          capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        raise RenderError("decode failed: " + " | ".join(proc.stderr.strip().splitlines()[-4:]))
    return proc.stderr


def _streams(info: dict, kind: str) -> list[dict]:
    return [s for s in info.get("streams", []) if s.get("codec_type") == kind]


def check_clip(path: Path, *, seconds: float, size: tuple[int, int]) -> dict:
    """Scene clip: exists, decodes, right size and length, not mostly black."""
    problems: list[str] = []
    if not path.is_file() or path.stat().st_size == 0:
        return {"ok": False, "problems": ["clip missing or empty"]}
    try:
        info = probe(path)
    except RenderError as exc:
        return {"ok": False, "problems": [str(exc)]}
    video = _streams(info, "video")
    if not video:
        problems.append("no video stream")
    else:
        wh = (video[0].get("width"), video[0].get("height"))
        if wh != size:
            problems.append(f"size {wh[0]}x{wh[1]} != {size[0]}x{size[1]}")
    dur = float(info.get("format", {}).get("duration") or 0)
    if abs(dur - seconds) > DURATION_TOLERANCE_S:
        problems.append(f"duration {dur:.2f}s != {seconds:.2f}s")
    black = 0.0
    try:
        err = _ffmpeg_stderr(["-i", str(path), "-vf", "blackdetect=d=0.1:pix_th=0.06",
                              "-an", "-f", "null", "-"])
        black = sum(float(m) for m in re.findall(r"black_duration:([\d.]+)", err))
    except RenderError as exc:
        problems.append(str(exc))
    if dur and black / dur > MAX_BLACK_FRACTION:
        problems.append(f"{black / dur:.0%} of the clip is black")
    return {"ok": not problems, "problems": problems, "duration": round(dur, 3),
            "black_seconds": round(black, 2)}


def check_audio(path: Path, *, expect_speech_seconds: float = 0.0) -> dict:
    """Soundtrack: decodes, integrated loudness in range, not silent."""
    problems: list[str] = []
    try:
        err = _ffmpeg_stderr(["-i", str(path), "-af",
                              "ebur128=framelog=quiet,silencedetect=n=-50dB:d=1.5", "-f", "null", "-"])
    except RenderError as exc:
        return {"ok": False, "problems": [str(exc)]}
    m = re.findall(r"I:\s+(-?[\d.]+) LUFS", err)
    lufs = float(m[-1]) if m else None
    silent = sum(float(x) for x in re.findall(r"silence_duration: ([\d.]+)", err))
    if lufs is None:
        problems.append("loudness not measurable")
    elif not (-20.0 <= lufs <= -12.0):
        problems.append(f"integrated loudness {lufs:.1f} LUFS outside -20..-12")
    total = float(probe(path).get("format", {}).get("duration") or 0)
    if total and silent / total > 0.6:
        problems.append(f"{silent / total:.0%} silence")
    return {"ok": not problems, "problems": problems, "lufs": lufs,
            "silence_seconds": round(silent, 2), "duration": round(total, 3)}


def check_continuity(scenes: list[dict], library: dict[str, str]) -> dict:
    """Each character must use the same library asset (by sha256) in every scene.

    scenes: [{"id": ..., "assets": {character_id: sha256}}]; library: {character_id: sha256}
    """
    problems = []
    for s in scenes:
        for cid, sha in (s.get("assets") or {}).items():
            if cid not in library:
                problems.append(f"{s['id']}: character {cid} not in library")
            elif library[cid] != sha:
                problems.append(f"{s['id']}: character {cid} drifted from its library version")
    return {"ok": not problems, "problems": problems}


def check_export(path: Path, *, seconds: float, size: tuple[int, int]) -> dict:
    """Final MP4: full decode without errors, both streams, right size and length."""
    problems: list[str] = []
    if not path.is_file():
        return {"ok": False, "problems": ["export missing"]}
    try:
        info = probe(path)
        err = _ffmpeg_stderr(["-v", "error", "-xerror", "-i", str(path), "-f", "null", "-"], timeout=900)
        if err.strip():
            problems.append("decoder warnings: " + err.strip().splitlines()[0][:160])
    except RenderError as exc:
        return {"ok": False, "problems": [str(exc)]}
    v, a = _streams(info, "video"), _streams(info, "audio")
    if not v:
        problems.append("no video stream")
    elif (v[0].get("width"), v[0].get("height")) != size:
        problems.append("wrong frame size")
    if not a:
        problems.append("no audio stream")
    dur = float(info.get("format", {}).get("duration") or 0)
    if abs(dur - seconds) > 0.5:
        problems.append(f"duration {dur:.2f}s, expected {seconds:.2f}s")
    return {"ok": not problems, "problems": problems, "duration": round(dur, 3),
            "bytes": int(info.get("format", {}).get("size") or 0),
            "video_codec": v[0].get("codec_name") if v else None,
            "audio_codec": a[0].get("codec_name") if a else None}
