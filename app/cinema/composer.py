"""Video composer: encode scene clips, grade, transitions, captions, export.

Everything here is FFmpeg (LGPL/GPL program, already in Flow's Docker image).
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from app.core.child_env import child_env
from app.cinema.cartoon import spoken
from app.cinema.story import LIGHTING

TRANSITION_SECONDS = 0.5
FPS = 24
# The encoder's own buffers are the largest cost of a render on a small server.
# At 720p its defaults look 40 frames ahead (240 MB). Clips that are encoded again
# look at none; the finished film looks at five, which keeps the file small.
LEAN_X264 = ["-x264-params", "rc-lookahead=0:sync-lookahead=0:ref=1:bframes=0"]
FILM_X264 = ["-x264-params", "rc-lookahead=5:sync-lookahead=0:ref=1:bframes=2"]
# ffmpeg 7 and later run each stage in its own thread, each with its own pool of
# freed memory; one shared pool that is returned at once saves about 20 MB.
_LEAN_MEMORY = {"MALLOC_ARENA_MAX": "1", "MALLOC_MMAP_THRESHOLD_": "65536", "MALLOC_TRIM_THRESHOLD_": "65536"}


def _env() -> dict[str, str]:
    return {**child_env(), **_LEAN_MEMORY}


def _run(args: list[str], *, timeout: int = 300, stdin=None) -> subprocess.CompletedProcess:
    return subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-filter_threads", "1", "-y", *args], check=True,
                          timeout=timeout, stdin=stdin, env=_env())


def probe(path: Path) -> dict[str, Any]:
    out = subprocess.check_output(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json",
                                   str(path)], timeout=30, env=_env())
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
             "-c:v", "libx264", "-preset", "veryfast",
             "-crf", "28" if preview else "16", "-threads", "1", *LEAN_X264, "-t", f"{duration:.3f}"]
    args += (["-map", "0:v:0", "-map", "1:a:0", "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2"]
             if audio else ["-an"])
    args.append(str(out))
    proc = subprocess.Popen(["ffmpeg", "-nostdin", "-v", "error", "-filter_threads", "1", "-y", *args], stdin=subprocess.PIPE, env=_env())
    assert proc.stdin is not None
    try:
        for frame in frames:
            proc.stdin.write(np.ascontiguousarray(frame, dtype=np.uint8).tobytes())
    finally:
        proc.stdin.close()
    if proc.wait(timeout=600) != 0:
        raise RuntimeError(f"encoding failed for {out.name}")


def fit_take(take: Path, mix: Path, size: tuple[int, int], out: Path, *, duration: float, own_sound: bool,
             narrated: bool, preview: bool) -> bool:
    """Crop a performed clip to the film's frame and length. True when its own sound was used."""
    w, h = size
    info = probe(take)
    length = float(info["format"]["duration"])
    if length < duration - 0.6:
        raise RuntimeError(f"the performed clip lasts {length:.1f}s, the scene needs {duration:.1f}s")
    heard = own_sound and any(s["codec_type"] == "audio" for s in info["streams"])
    # Up to half a second may be missing at the end: hold the last frame there.
    video = (f"[0:v]scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,crop={w}:{h},fps={FPS},"
             "tpad=stop_mode=clone:stop_duration=1,setsar=1,format=yuv420p[v]")
    sound = "[1:a]apad[a]"
    if heard:
        own = "[0:a]aresample=48000,aformat=channel_layouts=mono,loudnorm=I=-17:TP=-2:LRA=9,apad"
        if narrated:   # the clip steps back while the narrator speaks
            sound = (f"{own}[o];[1:a]asplit=2[n][k];[o][k]sidechaincompress=threshold=0.04:ratio=6:attack=20:release=400[d];"
                     "[d][n]amix=inputs=2:normalize=0,alimiter=limit=0.95:level=0[a]")
        else:
            sound = f"{own}[a]"
    _run(["-threads", "1", "-i", str(take), "-i", str(mix), "-filter_complex_threads", "1", "-filter_complex", f"{video};{sound}",
          "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "veryfast",
          "-crf", "26" if preview else "16", "-threads", "1", *LEAN_X264,
          "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2", "-t", f"{duration:.3f}", str(out)], timeout=600)
    return heard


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


ASSETS = Path(__file__).with_name("assets")
CAPTION_WORDS = 5
_MARKS = re.compile("[\u064b-\u0652]")      # vowel marks guide the voice; readers do not need them


def cartoon_captions_ass(scenes: list[dict[str, Any]], starts: list[float], size: tuple[int, int], path: Path) -> None:
    """Short, large phrases on screen exactly while they are spoken, above the phone app's own buttons."""
    w, h = size
    tall = h > w
    font = int(w * 0.118) if tall else int(h * 0.095)
    margin = int(h * (0.215 if tall else 0.07))
    side = int(w * 0.09)
    head = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {w}", f"PlayResY: {h}", "WrapStyle: 0", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
        "MarginR, MarginV, Encoding",
        *(f"Style: {name},Flow Tajawal,{fs},{colour},&H000000FF,&H0030212A,&H80000000,0,0,0,0,100,100,0,0,1,"
          f"{max(2, fs // 11)},0,{align},{side},{side},{mv},-1"
          for name, fs, colour, align, mv in (("Say", font, "&H00FFFFFF", 2, margin),
                                              ("Other", font, "&H007FD8FF", 2, margin),
                                              ("Banner", int(font * 1.25), "&H007FD8FF", 8, int(h * 0.12)))),
        "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    lead = next((d["character"] for s in scenes for d in s.get("dialogue", [])), "")
    for scene, start in zip(scenes, starts):
        banner = (scene.get("stage") or {}).get("banner")
        if banner:
            head.append(f"Dialogue: 1,{_ass_time(start + 0.5)},{_ass_time(start + min(4.2, float(scene['duration']) - 0.5))},"
                        f"Banner,,0,0,0,,{{\\fad(250,250)}}{_ass_text(banner)}")
        if (scene.get("stage") or {}).get("place") == "letter":
            continue      # the words are on the page already
        for turn, line in zip((scene.get("audio") or {}).get("turns", []), spoken(scene)):
            words = _MARKS.sub("", line["line"]).split()
            n = max(1, -(-len(words) // CAPTION_WORDS))
            parts = [" ".join(words[len(words) * i // n:len(words) * (i + 1) // n]) for i in range(n)]
            total = sum(len(p) for p in parts) or 1
            t = turn["start"]
            for part in parts:
                end = t + (turn["end"] - turn["start"]) * len(part) / total
                style = "Say" if line["character"] == lead else "Other"
                head.append(f"Dialogue: 0,{_ass_time(start + t)},{_ass_time(start + end)},{style},,0,0,0,,{_ass_text(part)}")
                t = end
    path.write_text("\n".join(head) + "\n", encoding="utf-8")


MAX_FILM_BYTES = 27 * 1024 * 1024   # the library keeps up to 30 MB
JOIN_AT_ONCE = 4   # every clip in one ffmpeg call stays open and buffered in memory


def _at_once(size: tuple[int, int]) -> int:
    """Fewer clips together when their frames are larger."""
    return JOIN_AT_ONCE if min(size) < 720 else 2


def _patience(seconds: float) -> int:
    """A shared half CPU encodes 720p at a few frames a second."""
    return max(900, int(seconds * 15))


def _join_graph(durs: list[float], transitions: list[str]) -> tuple[list[str], str, str, list[float]]:
    """Crossfade filters for clips in order: (filters, video label, audio label, start times)."""
    filters: list[str] = []
    starts = [0.0]
    v_prev, a_prev, offset = "[0:v]", "[0:a]", 0.0
    if len(durs) > 1:   # crossfades need one time base; parts and single clips have different ones
        filters += [f"[{i}:v]settb=AVTB[t{i}]" for i in range(len(durs))]
        v_prev = "[t0]"
    for i in range(1, len(durs)):
        offset += durs[i - 1] - TRANSITION_SECONDS
        starts.append(offset)
        filters.append(f"{v_prev}[t{i}]xfade=transition={transitions[i - 1]}:duration={TRANSITION_SECONDS}:offset={offset:.3f}[v{i}]")
        filters.append(f"{a_prev}[{i}:a]acrossfade=d={TRANSITION_SECONDS}[a{i}]")
        v_prev, a_prev = f"[v{i}]", f"[a{i}]"
    return filters, v_prev, a_prev, starts


def _inputs(clips: list[Path]) -> list[str]:
    # One decoder thread per clip keeps memory low.
    return [arg for c in clips for arg in ("-threads", "1", "-i", str(c))]


def _join_parts(clips: list[Path], durs: list[float], transitions: list[str], out: Path,
                at_once: int) -> tuple[list[Path], list[float], list[str]]:
    """Join a long film's clips a few at a time into near-lossless parts."""
    parts, part_durs, part_transitions = [], [], []
    for k in range(0, len(clips), at_once):
        group, group_durs = clips[k:k + at_once], durs[k:k + at_once]
        part_transitions.append(transitions[k + len(group) - 1])
        length = sum(group_durs) - TRANSITION_SECONDS * (len(group) - 1)
        part_durs.append(length)
        if len(group) == 1:
            parts.append(group[0])
            continue
        filters, v, a, _ = _join_graph(group_durs, transitions[k:k + len(group)])
        part = out.with_name(f"{out.stem}-part{k // at_once}.mkv")
        _run([*_inputs(group), "-filter_complex_threads", "1", "-filter_complex", ";".join(filters), "-map", v, "-map", a,
              "-c:v", "libx264", "-preset", "ultrafast", "-crf", "12", "-pix_fmt", "yuv420p", "-threads", "1", *LEAN_X264,
              "-c:a", "pcm_s16le", "-t", f"{length:.3f}", str(part)], timeout=_patience(length))
        parts.append(part)
    return parts, part_durs, part_transitions


def _size_cap(seconds: float) -> list[str]:
    """Keep the film under the library's size limit; only busy, fast-cut films ever reach it."""
    rate = int(MAX_FILM_BYTES * 8 / max(seconds, 1) / 1000) - 160
    return ["-maxrate", f"{rate}k", "-bufsize", f"{rate}k"]


def assemble(clips: list[Path], scenes: list[dict[str, Any]], size: tuple[int, int], out: Path, *,
             captions: bool = True, upscale_to: tuple[int, int] | None = None, preview: bool = False,
             credit: str = "", music: Path | None = None) -> dict[str, Any]:
    """Join clips with crossfades, burn captions and export an MP4."""
    durs = [float(s["duration"]) for s in scenes]
    transitions = [s.get("transition", "fade") for s in scenes]
    starts = _join_graph(durs, transitions)[3]
    total = sum(durs) - TRANSITION_SECONDS * (len(clips) - 1)
    joined = (clips, durs, transitions)
    at_once, level = _at_once(size), 0
    try:
        while len(joined[0]) > at_once:   # in rounds, until few enough are left for the last pass
            before = joined[0]
            level += 1
            joined = _join_parts(*joined, out.with_name(f"{out.stem}-r{level}.mp4"), at_once)
            for part in before:
                if part not in clips and part not in joined[0]:
                    part.unlink(missing_ok=True)
        filters, v_last, a_last, _ = _join_graph(joined[1], joined[2])
        post = []
        if captions:
            ass = out.with_suffix(".ass")
            if any("stage" in s for s in scenes):
                cartoon_captions_ass(scenes, starts, size, ass)
            else:
                captions_ass(scenes, starts, size, ass)
            post.append(f"ass={ass.as_posix()}:fontsdir={ASSETS.as_posix()}")
        if upscale_to and upscale_to != size:
            post.append(f"scale={upscale_to[0]}:{upscale_to[1]}:flags=lanczos,unsharp=5:5:0.6")
        post.append("fade=t=out:st=%.3f:d=0.6,format=yuv420p" % max(0.0, total - 0.6))
        filters.append(f"{v_last}{','.join(post)}[vout]")
        audio = a_last if len(joined[0]) > 1 else "0:a"
        if music:   # the music steps back while someone speaks or a blow lands
            source = audio if audio.startswith("[") else f"[{audio}]"
            filters.append(f"{source}asplit=2[voice][key];[{len(joined[0])}:a]volume=0.55[m];"
                           "[m][key]sidechaincompress=threshold=0.05:ratio=5:attack=15:release=350[duck];"
                           "[voice][duck]amix=inputs=2:normalize=0:duration=first,alimiter=limit=0.93:level=0[aout]")
            audio = "[aout]"
        _run([*_inputs(joined[0]), *(["-i", str(music)] if music else []),
              "-filter_complex_threads", "1", "-filter_complex", ";".join(filters),
              "-map", "[vout]", "-map", audio,
              "-c:v", "libx264", "-preset", "veryfast", "-crf", "26" if preview else "19",
              "-threads", "1", *FILM_X264, *_size_cap(total), "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart",
              *(["-metadata", f"comment={credit}"] if credit else []), "-t", f"{total:.3f}", str(out)], timeout=_patience(total))
    finally:
        for part in joined[0]:
            if part not in clips:
                part.unlink(missing_ok=True)
    return {"path": str(out), "duration": round(total, 3), "starts": starts}


def start_times(scenes: list[dict[str, Any]]) -> list[float]:
    return _join_graph([float(s["duration"]) for s in scenes], ["fade"] * len(scenes))[3]


def decode_check(path: Path) -> bool:
    try:
        _run(["-i", str(path), "-f", "null", "-"], timeout=300)
        return True
    except subprocess.SubprocessError:
        return False


def loudness(path: Path) -> dict[str, float | None]:
    proc = subprocess.run(["ffmpeg", "-nostdin", "-i", str(path), "-af", "volumedetect", "-vn", "-f", "null", "-"],
                          capture_output=True, text=True, timeout=120, env=_env())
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
                             capture_output=True, timeout=60, check=True, env=_env()).stdout
        if len(raw) == w * h * 3:
            frames.append(np.frombuffer(raw, np.uint8).reshape(h, w, 3))
    return frames
