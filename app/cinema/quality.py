"""Quality engine: measure each scene and the export, name what failed.

The pipeline regenerates only scenes listed in ``failed_scenes`` and never
loops: retries are bounded by the pipeline's ``max_retries``.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from app.cinema import composer, vision

SAMPLE = (320, 180)


def check_scene(scene: dict[str, Any], clip: Path, size: tuple[int, int], audio: dict[str, Any],
                sprite_similarity: dict[str, float] | None = None) -> dict[str, Any]:
    issues: list[str] = []
    warnings: list[str] = []
    try:
        info = composer.probe(clip)
    except Exception:  # noqa: BLE001
        return {"passed": False, "issues": ["clip cannot be read"], "warnings": []}
    streams = {s["codec_type"]: s for s in info.get("streams", [])}
    v = streams.get("video", {})
    dur = float(info.get("format", {}).get("duration", 0))
    if (v.get("width"), v.get("height")) != tuple(size):
        issues.append(f"resolution {v.get('width')}x{v.get('height')} != {size[0]}x{size[1]}")
    if abs(dur - float(scene["duration"])) > 0.2:
        issues.append(f"duration {dur:.2f}s, expected {float(scene['duration']):.2f}s")
    if "audio" not in streams:
        issues.append("no audio track")
    sw = SAMPLE if size[0] >= size[1] else (SAMPLE[1], SAMPLE[0])
    frames = composer.sample_frames(clip, 8, sw)
    frame_reports = [vision.analyse_frame(f) for f in frames]
    if any(r["black"] for r in frame_reports[1:-1]):
        issues.append("black frames inside the scene")
    temporal = vision.temporal(frames)
    if scene.get("camera") != "static" and temporal.get("frozen_ratio", 0) > 0.85:
        issues.append("picture does not move although the shot has camera motion")
    if temporal.get("flicker", 0) > 12 and not scene.get("shots"):   # an action scene cuts between pictures
        issues.append(f"brightness flicker {temporal['flicker']}")
    sharp = float(np.median([r["sharpness"] for r in frame_reports])) if frame_reports else 0.0
    if sharp < 3:
        warnings.append(f"soft picture (sharpness {sharp:.1f})")
    loud = composer.loudness(clip)
    expects_speech = bool(scene.get("narration") or scene.get("dialogue"))
    if expects_speech and not audio.get("voice_backend"):
        warnings.append("no voice engine available; scene has ambience and captions only")
    if loud["mean_db"] is not None and loud["mean_db"] < -50:
        issues.append(f"audio nearly silent ({loud['mean_db']} dB)")
    if loud["peak_db"] is not None and loud["peak_db"] > -0.1:
        warnings.append("audio peaks touch 0 dB")
    if expects_speech and not audio.get("fits", True):
        warnings.append("speech was sped up to the limit and may be cut")
    for cid, sim in (sprite_similarity or {}).items():
        if sim < 0.8:
            issues.append(f"character {cid} drifted from its reference (similarity {sim:.2f})")
    return {
        "passed": not issues, "issues": issues, "warnings": warnings,
        "metrics": {
            "duration": round(dur, 3), "sharpness": round(sharp, 1), "temporal": temporal,
            "loudness": loud, "lighting": frame_reports[len(frame_reports) // 2]["lighting"] if frame_reports else None,
            "composition": frame_reports[len(frame_reports) // 2]["composition"] if frame_reports else None,
            "character_similarity": sprite_similarity or {},
        },
    }


def check_export(path: Path, *, target_seconds: float, size: tuple[int, int]) -> dict[str, Any]:
    issues: list[str] = []
    try:
        info = composer.probe(path)
    except Exception:  # noqa: BLE001
        return {"passed": False, "issues": ["export cannot be read"]}
    streams = {s["codec_type"]: s for s in info.get("streams", [])}
    v = streams.get("video", {})
    dur = float(info.get("format", {}).get("duration", 0))
    if abs(dur - target_seconds) > 0.6:
        issues.append(f"duration {dur:.2f}s, target {target_seconds:.2f}s")
    if (v.get("width"), v.get("height")) != tuple(size):
        issues.append("wrong export resolution")
    if v.get("codec_name") != "h264" or "audio" not in streams:
        issues.append("export is not H.264 with audio")
    decodes = composer.decode_check(path)
    if not decodes:
        issues.append("export has decode errors")
    return {
        "passed": not issues, "issues": issues,
        "metrics": {"duration": round(dur, 3), "width": v.get("width"), "height": v.get("height"),
                    "fps": v.get("r_frame_rate"), "video_codec": v.get("codec_name"),
                    "audio_codec": streams.get("audio", {}).get("codec_name"),
                    "bytes": int(info["format"].get("size", 0)), "decodes_cleanly": decodes,
                    "loudness": composer.loudness(path)},
    }
