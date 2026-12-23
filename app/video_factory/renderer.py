"""Local render engines: scenes, sound and final composition (FFmpeg).

Everything here shells out to ffmpeg/espeak-ng with argument lists (never a
shell string), writes into a caller-owned directory, and raises RenderError
with ffmpeg's own message on failure.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from app.video_factory.engines import (camera_filter, character_path, lighting_chain,
                                       transition_name)
from app.video_factory.storyboard import Scene, Storyboard

FPS = 30
# Docker installs fonts-hosny-amiri and sets VIDEO_FACTORY_ARABIC_FONT=Amiri.
ARABIC_FONT_FAMILY = os.getenv("VIDEO_FACTORY_ARABIC_FONT", "Noto Naskh Arabic")
LATIN_FONT_FAMILY = "DejaVu Sans"


class RenderError(RuntimeError):
    pass


def _run(cmd: list[str], *, timeout: float = 900) -> subprocess.CompletedProcess:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise RenderError(f"{cmd[0]} timed out after {timeout:.0f}s") from exc
    except FileNotFoundError as exc:
        raise RenderError(f"{cmd[0]} is not installed") from exc
    if proc.returncode != 0:
        tail = (proc.stderr or "").strip().splitlines()[-6:]
        raise RenderError(f"{cmd[0]} failed: " + " | ".join(tail))
    return proc


# ── Scene (camera + motion + lighting) ───────────────────────────────────────

def render_scene(scene: Scene, *, plate: Path, characters: dict[str, Path], out: Path,
                 size: tuple[int, int], fps: int = FPS, crf: int = 20) -> Path:
    """Render one silent scene clip of exactly scene.seconds."""
    w, h = size
    sec = scene.seconds
    if not plate.is_file():
        raise RenderError(f"plate not found: {plate.name}")
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y",
           "-loop", "1", "-framerate", str(fps), "-t", f"{sec:.3f}", "-i", str(plate)]
    layers = []
    for sc in scene.characters:
        path = characters.get(sc.character_id)
        if path is None or not path.is_file():
            raise RenderError(f"character asset missing: {sc.character_id}")
        cmd += ["-loop", "1", "-framerate", str(fps), "-t", f"{sec:.3f}", "-i", str(path)]
        layers.append(sc)

    bg = f"[0:v]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},format=rgb24"
    if scene.depth_of_field and layers:
        bg += ",gblur=sigma=6"
    bg += "," + camera_filter(scene.camera, scene.camera_strength, w, h, sec) + "[bg]"
    graph = [bg]
    prev = "bg"
    for i, sc in enumerate(layers, start=1):
        ch_h = int(h * sc.scale) // 2 * 2
        graph.append(f"[{i}:v]scale=-2:{ch_h},format=rgba[c{i}]")
        graph.append(f"[{prev}][c{i}]overlay={character_path(sc.motion, sc.x, sec, sc.scale)}"
                     f":eval=frame:format=auto[v{i}]")
        prev = f"v{i}"
    graph.append(f"[{prev}]{lighting_chain(scene.lighting, scene.flicker)},"
                 f"fps={fps},format=yuv420p[out]")
    cmd += ["-filter_complex", ";".join(graph), "-map", "[out]", "-t", f"{sec:.3f}",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf),
            "-pix_fmt", "yuv420p", "-an", str(out)]
    out.parent.mkdir(parents=True, exist_ok=True)
    _run(cmd)
    return out


# ── Sound ────────────────────────────────────────────────────────────────────

# Neural voices (Piper, MIT runtime). Each entry: language → (file under FLOW_MODELS_DIR, credit).
# ClArTTS: classical-Arabic audiobook voice, dataset CC BY 4.0 → attribution required.
PIPER_VOICES = {
    "ar": ("piper/ar_JO-clartts-medium.onnx",
           "Voice: Piper ar_JO-clartts-medium, trained on ClArTTS (clartts.com), CC BY 4.0"),
}


def voice_engine(language: str) -> tuple[str, str | None, str | None]:
    """(engine id, model path, attribution). Piper when its voice is installed, else espeak-ng."""
    entry = PIPER_VOICES.get(language)
    if entry and os.getenv("VIDEO_FACTORY_VOICE", "auto") != "espeak":
        path = Path(os.getenv("FLOW_MODELS_DIR", os.path.expanduser("~/.cache/flow-models"))) / entry[0]
        if path.is_file() and path.with_suffix(".onnx.json").is_file():
            try:
                import piper_tts  # noqa: F401
                return f"piper:{path.stem}", str(path), entry[1]
            except ImportError:
                pass
    return "espeak-ng", None, None


def tts_available() -> bool:
    return shutil.which("espeak-ng") is not None or voice_engine("ar")[0] != "espeak-ng"


_piper_cache: dict[str, object] = {}


def synthesize_voice(text: str, *, language: str, out: Path) -> Path:
    """Local text-to-speech (Piper neural voice, or espeak-ng), cleaned and resampled to 48 kHz."""
    if not text.strip():
        raise RenderError("empty narration")
    raw = out.with_suffix(".raw.wav")
    engine, model, _ = voice_engine(language)
    if model:
        import wave

        from piper_tts import PiperVoice
        voice = _piper_cache.get(model) or PiperVoice.load(model)
        _piper_cache[model] = voice
        with wave.open(str(raw), "wb") as w:
            voice.synthesize_wav(text, w)
        chain = "highpass=f=70,aresample=48000"              # neural voice: no denoise needed
    else:
        voice_id = "ar" if language == "ar" else "en-us"
        _run(["espeak-ng", "-v", voice_id, "-s", "135", "-p", "42", "-w", str(raw), text], timeout=120)
        chain = "highpass=f=80,lowpass=f=9000,afftdn=nf=-30,aresample=48000"
    _run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(raw), "-af", chain, "-ac", "1", str(out)])
    raw.unlink(missing_ok=True)
    return out


MAX_TEMPO = 1.25
VOICE_LEAD_IN = 0.35


def narration_slot(board: Storyboard, index: int) -> float:
    """Seconds a scene's narration may last before the next scene's narration starts."""
    scene = board.scenes[index]
    overlap = board.transition_seconds if index < len(board.scenes) - 1 else 0.0
    return round(scene.seconds - overlap - VOICE_LEAD_IN - 0.15, 3)


def fit_voice(path: Path, slot: float) -> dict:
    """Speed narration up (pitch kept, at most MAX_TEMPO) so it fits its slot.

    Raises RenderError when even MAX_TEMPO is not enough, so voices never overlap.
    """
    dur = media_seconds(path)
    if dur <= slot:
        return {"seconds": round(dur, 3), "tempo": 1.0}
    tempo = dur / slot
    if tempo > MAX_TEMPO:
        raise RenderError(f"narration is {dur:.1f}s but the scene allows {slot:.1f}s; "
                          "shorten the text or lengthen the scene")
    fitted = path.with_suffix(".fit.wav")
    _run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(path),
          "-af", f"atempo={tempo:.4f}", str(fitted)])
    fitted.replace(path)
    return {"seconds": round(media_seconds(path), 3), "tempo": round(tempo, 3)}


def media_seconds(path: Path) -> float:
    proc = _run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=nw=1:nk=1", str(path)], timeout=60)
    return float(proc.stdout.strip() or 0)


def _sfx_source(kind: str, seconds: float) -> str:
    if kind == "wind":
        return (f"anoisesrc=color=brown:amplitude=0.25:d={seconds:.2f},lowpass=f=420,"
                f"volume='0.6+0.4*sin(t*0.7)':eval=frame")
    if kind == "chime":
        return (f"sine=f=1318:d={min(seconds, 3):.2f},volume='0.35*exp(-t*1.6)':eval=frame,"
                f"apad=whole_dur={seconds:.2f}")
    if kind == "rumble":
        return f"sine=f=48:d={seconds:.2f},volume=0.5,lowpass=f=120"
    return f"anullsrc=r=48000:cl=mono,atrim=0:{seconds:.2f}"


def scene_offsets(board: Storyboard) -> list[float]:
    """Start time of each scene in the final cut (after cross-fade overlaps)."""
    offsets, t = [], 0.0
    for i, s in enumerate(board.scenes):
        offsets.append(round(t, 3))
        t += s.seconds - (board.transition_seconds if i < len(board.scenes) - 1 else 0)
    return offsets


def mix_soundtrack(board: Storyboard, voices: dict[str, Path], out: Path) -> Path:
    """Narration placed per scene + ambience/effects bed, loudness-normalised."""
    total = board.total_seconds()
    offsets = scene_offsets(board)
    inputs: list[str] = []
    graph: list[str] = []
    labels: list[str] = []
    idx = 0
    for scene, start in zip(board.scenes, offsets):
        vp = voices.get(scene.id)
        if vp:
            inputs += ["-i", str(vp)]
            delay = int((start + VOICE_LEAD_IN) * 1000)
            graph.append(f"[{idx}:a]aresample=48000,adelay={delay}:all=1,"
                         f"apad=whole_dur={total:.3f}[n{idx}]")
            labels.append(f"n{idx}")
            idx += 1
        for k, kind in enumerate(s for s in scene.sfx if s != "none"):
            inputs += ["-f", "lavfi", "-i", _sfx_source(kind, scene.seconds)]
            delay = int(start * 1000)
            vol = "0.22" if kind == "wind" else "0.35"
            graph.append(f"[{idx}:a]aresample=48000,volume={vol},afade=t=in:d=0.4,"
                         f"afade=t=out:st={max(scene.seconds - 0.6, 0):.2f}:d=0.6,"
                         f"adelay={delay}:all=1,apad=whole_dur={total:.3f}[s{idx}]")
            labels.append(f"s{idx}")
            idx += 1
    if not labels:
        inputs += ["-f", "lavfi", "-i", f"anullsrc=r=48000:cl=mono,atrim=0:{total:.3f}"]
        labels.append(f"{idx}:a")
    mix = "".join(f"[{lab}]" for lab in labels)
    graph.append(f"{mix}amix=inputs={len(labels)}:duration=longest:normalize=0,"
                 f"atrim=0:{total:.3f},loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000[mix]")
    _run(["ffmpeg", "-nostdin", "-v", "error", "-y", *inputs,
          "-filter_complex", ";".join(graph), "-map", "[mix]",
          "-ac", "2", "-c:a", "pcm_s16le", str(out)])
    return out


# ── Captions ─────────────────────────────────────────────────────────────────

def _ass_time(t: float) -> str:
    cs = int(round(t * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def write_captions(board: Storyboard, size: tuple[int, int], out: Path) -> Path | None:
    w, h = size
    lines = [(s, t) for s, t in zip(board.scenes, scene_offsets(board)) if s.caption.strip()]
    if not lines:
        return None
    font = ARABIC_FONT_FAMILY if board.language == "ar" else LATIN_FONT_FAMILY
    fs = int(h * (0.032 if h > w else 0.05))
    header = (
        "[Script Info]\nScriptType: v4.00+\n"
        f"PlayResX: {w}\nPlayResY: {h}\nWrapStyle: 0\n\n"
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
        "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, "
        "Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Default,{font},{fs},&H00FFFFFF,&H00FFFFFF,&H00101010,&H64000000,1,0,0,0,"
        f"100,100,0,0,1,{max(2, fs // 14)},1,2,{int(w * 0.08)},{int(w * 0.08)},{int(h * 0.09)},1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    events = []
    for scene, start in lines:
        end = start + scene.seconds - 0.2
        text = re.sub(r"[{}\\\n\r]", " ", scene.caption).strip()
        if board.language == "ar":
            text = f"\u200f{text}\u200f"   # RLM: right-to-left base direction for punctuation
        events.append(f"Dialogue: 0,{_ass_time(start + 0.3)},{_ass_time(end)},Default,,0,0,0,,"
                      f"{{\\fad(250,250)}}{text}")
    out.write_text(header + "\n".join(events) + "\n", encoding="utf-8")
    return out


def _vtt_time(t: float) -> str:
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def write_vtt(board: Storyboard, out: Path) -> Path:
    """WebVTT captions (same timing as the burned-in ones) for players and screen readers."""
    cues = ["WEBVTT", ""]
    for n, (scene, start) in enumerate(zip(board.scenes, scene_offsets(board)), start=1):
        text = (scene.caption or scene.narration).strip().replace("-->", "→")
        if text:
            cues += [str(n), f"{_vtt_time(start + 0.3)} --> {_vtt_time(start + scene.seconds - 0.2)}", text, ""]
    out.write_text("\n".join(cues), encoding="utf-8")
    return out


# ── Composer ─────────────────────────────────────────────────────────────────

def compose(board: Storyboard, clips: list[Path], soundtrack: Path, out: Path, *,
            size: tuple[int, int], captions: Path | None, fonts_dir: str | None = None,
            credits: list[str] | None = None) -> Path:
    """Join scene clips with transitions, burn captions, add the soundtrack, export MP4."""
    if len(clips) != len(board.scenes):
        raise RenderError("clip count does not match scene count")
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y"]
    for c in clips:
        cmd += ["-i", str(c)]
    cmd += ["-i", str(soundtrack)]
    graph, prev, t = [], "0:v", 0.0
    T = board.transition_seconds
    for i in range(1, len(clips)):
        t += board.scenes[i - 1].seconds - T
        name = transition_name(board.scenes[i - 1].transition_out)
        if T == 0:
            raise RenderError("transition_seconds must be > 0 to join scenes")
        if name is None:
            # Hard cut in the middle of the overlap, so timing (and audio sync)
            # matches the cross-faded scenes exactly. In xfade, P runs 1 → 0.
            graph.append(f"[{prev}][{i}:v]xfade=transition=custom:expr='if(gt(P\\,0.5)\\,A\\,B)'"
                         f":duration={T:.3f}:offset={t:.3f}[x{i}]")
        else:
            graph.append(f"[{prev}][{i}:v]xfade=transition={name}:duration={T:.3f}:offset={t:.3f}[x{i}]")
        prev = f"x{i}"
    tail = f"[{prev}]"
    post = []
    if captions is not None:
        esc = str(captions).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
        sub = f"subtitles='{esc}'"
        if fonts_dir:
            sub += f":fontsdir='{fonts_dir}'"
        post.append(sub)
    post.append("format=yuv420p")
    graph.append(f"{tail}{','.join(post)}[vout]")
    cmd += ["-filter_complex", ";".join(graph), "-map", "[vout]", "-map", f"{len(clips)}:a",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-r", str(FPS),
            "-c:a", "aac", "-b:a", "160k", "-shortest", "-movflags", "+faststart",
            "-metadata", f"title={board.title}", "-metadata", "comment=" + " | ".join(credits or []), str(out)]
    _run(cmd, timeout=1800)
    return out


def probe(path: Path) -> dict:
    proc = _run(["ffprobe", "-v", "error", "-show_entries",
                 "format=duration,size:stream=codec_type,codec_name,width,height,r_frame_rate",
                 "-of", "json", str(path)], timeout=60)
    return json.loads(proc.stdout or "{}")
