"""Native sound engine: Arabic text-to-speech, clean-up, ambience, effects
and the voice envelope that drives lip sync for Flow's characters.

Voice backends, best first: Piper (GPL program, clear neural voice; needs an
approved voice model in FLOW_VOICE_MODEL) then eSpeak NG (GPL program,
always free, robotic). With neither, scenes get ambience only and the quality
report says so. Paid TTS is never called from here.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import wave
from importlib.util import find_spec
from pathlib import Path
from typing import Any

import numpy as np

from app.cinema import score, voices
from app.core.child_env import child_env

RATE = 48000
MOOD_TONE = {"dawn": 110.0, "day": 146.8, "golden": 130.8, "dusk": 98.0, "night": 73.4, "studio": 164.8}


def _ff(*args: str, timeout: int = 120) -> None:
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *args], check=True, timeout=timeout, env=child_env())


def _voice_model() -> str:
    return (os.environ.get("FLOW_VOICE_MODEL") or os.environ.get("FLOW_SHORTS_PIPER_MODEL") or "").strip()


def tts_backend() -> str | None:
    model = _voice_model()
    if model and Path(model).is_file() and find_spec("piper_tts") is not None:
        return "piper"
    if shutil.which("espeak-ng"):
        return "espeak-ng"
    return None


_NARRATOR = voices.NARRATOR
_ONE_VOICE = threading.Lock()   # the model needs memory; a small server loads it once at a time
# Give freed memory back at once: 100 MB held while speaking instead of about 300.
_LEAN_MEMORY = {"MALLOC_ARENA_MAX": "1", "MALLOC_MMAP_THRESHOLD_": "65536", "MALLOC_TRIM_THRESHOLD_": "65536"}
NEURAL_CREDIT = "Voice: Piper ar_JO-clartts-medium, trained on ClArTTS (clartts.com), CC BY 4.0"


def _speak_neural(text: str, raw: Path, voice: str) -> str:
    """Clear Arabic speech into ``raw``; returns the filters that shape this voice."""
    model = _voice_model()
    with _ONE_VOICE:
        subprocess.run([sys.executable, "-I", str(Path(__file__).with_name("neural_voice.py")), model, str(raw)],
                       input=text.encode(), check=True, timeout=180, capture_output=True, env={**child_env(), **_LEAN_MEMORY})
    with wave.open(str(raw), "rb") as handle:
        rate = handle.getframerate()
    pitch, tempo, robotic = voices.neural_style(voice)
    chain = [f"asetrate={round(rate * pitch)}", f"aresample={RATE}", f"atempo={tempo / pitch:.4f}"]
    if robotic:
        chain.append("aecho=0.8:0.7:12:0.4")
    return ",".join(chain)


def speak(text: str, out: Path, *, voice: str = "ar", language: str = "ar") -> str | None:
    """Synthesize one line to a 48 kHz mono WAV. Returns the backend or None."""
    arabic = language.startswith("ar")
    backend = tts_backend()
    if backend == "piper" and not arabic:   # the neural voice speaks Arabic only
        backend = "espeak-ng" if shutil.which("espeak-ng") else None
    raw = out.with_suffix(".raw.wav")
    clean = "highpass=f=80,loudnorm=I=-16:TP=-1.5:LRA=7"
    if backend == "piper":
        clean = f"{_speak_neural(text, raw, voice)},{clean}"
    elif backend == "espeak-ng":
        lang = "ar" if arabic else "en"
        variant, pitch, speed = voices.parse(voice)
        subprocess.run(["espeak-ng", "-v", f"{lang}+{variant}" if variant else lang, "-p", str(pitch), "-s", str(speed),
                        "-w", str(raw), text], check=True, timeout=60, capture_output=True, env=child_env())
        clean = "afftdn=nf=-25," + clean
    else:
        return None
    _ff("-i", str(raw), "-af", clean, "-ar", str(RATE), "-ac", "1", str(out))
    raw.unlink(missing_ok=True)
    return backend


def duration_of(path: Path) -> float:
    with wave.open(str(path), "rb") as w:
        return w.getnframes() / float(w.getframerate())


def envelope(path: Path, step: float = 0.04) -> list[float]:
    """Normalised RMS every ``step`` seconds (25 per second by default)."""
    with wave.open(str(path), "rb") as w:
        data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32)
        rate = w.getframerate()
    hop = max(1, int(rate * step))
    if not len(data):
        return []
    rms = np.sqrt(np.array([np.mean(data[i:i + hop] ** 2) for i in range(0, len(data), hop)]) + 1e-9)
    peak = rms.max() or 1.0
    return [round(float(v / peak), 3) for v in rms]


def _silence(path: Path, seconds: float) -> None:
    _ff("-f", "lavfi", "-i", f"anullsrc=r={RATE}:cl=mono", "-t", f"{seconds:.3f}", str(path))


def synthesize_lines(scene: dict[str, Any], characters: list[dict[str, Any]], work: Path, *,
                     language: str = "ar") -> dict[str, Any]:
    """Speak the scene's narration and dialogue; returns the parts and their length."""
    work.mkdir(parents=True, exist_ok=True)
    voices = {c["name"]: c.get("voice", "ar") for c in characters}
    ids = {c["name"]: c["id"] for c in characters}
    parts: list[dict[str, Any]] = []
    backend = None
    if scene.get("narration"):
        p = work / "narration.wav"
        backend = speak(scene["narration"], p, voice=_NARRATOR, language=language) or backend
        if p.exists():
            parts.append({"path": str(p), "who": None, "seconds": duration_of(p)})
    for k, line in enumerate(scene.get("dialogue", [])):
        p = work / f"line{k}.wav"
        if line.get("recording"):      # the owner's own voice, cleaned and levelled like the others
            _ff("-i", str(line["recording"]), "-af", "highpass=f=80,afftdn=nf=-25,silenceremove=start_periods=1:start_threshold=-45dB,"
                "areverse,silenceremove=start_periods=1:start_threshold=-45dB,areverse,loudnorm=I=-16:TP=-1.5:LRA=7",
                "-ar", str(RATE), "-ac", "1", str(p))
            parts.append({"path": str(p), "who": ids.get(line["character"]), "seconds": duration_of(p)})
            continue
        backend = speak(line["line"], p, voice=voices.get(line["character"], "ar"), language=language) or backend
        if p.exists():
            parts.append({"path": str(p), "who": ids.get(line["character"]), "seconds": duration_of(p)})
    total = sum(x["seconds"] for x in parts) + GAP * max(0, len(parts) - 1)
    return {"parts": parts, "speech_seconds": round(total, 3), "voice_backend": backend}


GAP = 0.25
LEAD_IN = 0.3
TAIL = 0.5   # the crossfade into the next scene; speech ends before it


def fit_durations(speech: list[float], total: float, minimum: float = 3.0) -> list[float]:
    """Give each scene room for its speech, then scale to the target total."""
    want = [max(minimum, s + LEAD_IN + 0.5) for s in speech]
    scale = total / sum(want)
    out = [round(w * scale, 2) for w in want]
    out[-1] = round(total - sum(out[:-1]), 2)
    return out


COMFORT_TEMPO = 1.15     # speech this much faster still sounds natural
MAX_TEMPO = 1.35
MAX_FILM_SECONDS = 360.0


def make_room_for_speech(durations: list[float], speech: list[float]) -> list[float]:
    """Lengthen the scenes whose speech would be rushed or cut; never shorten one."""
    out = durations
    for tempo in (COMFORT_TEMPO, MAX_TEMPO):   # a long film speaks faster before it grows without end
        out = [
            round(s / tempo + LEAD_IN + TAIL + 0.1, 2) if s > (d - LEAD_IN - TAIL) * (tempo + 0.05) else d
            for d, s in zip(durations, speech)
        ]
        if sum(out) <= MAX_FILM_SECONDS:
            return out
    return durations if sum(durations) >= MAX_FILM_SECONDS else out


def mix_scene(scene: dict[str, Any], lines: dict[str, Any], work: Path,
              cues: list[tuple[float, str]] | None = None) -> dict[str, Any]:
    """Mix speech, ambience (or an action scene's effects) and limiter into the scene's final WAV."""
    dur = float(scene["duration"])
    parts = lines["parts"]
    speech_len = lines["speech_seconds"]
    tempo = 1.0
    lead = float(scene.get("lead_in", LEAD_IN))
    budget = dur - lead - TAIL
    if speech_len > budget > 0:
        tempo = min(MAX_TEMPO, speech_len / budget)
    env = [0.0] * int(dur * 25 + 1)
    speakers: list[str] = []
    turns: list[dict[str, Any]] = []      # who speaks when: captions and acting follow it
    voice_track = work / "voice.wav"
    if parts:
        inputs, filters, t = [], [], lead
        for i, part in enumerate(parts):
            inputs += ["-i", part["path"]]
            delay = int(t * 1000)
            filters.append(f"[{i}]atempo={tempo:.3f},adelay={delay}|{delay}[a{i}]")
            turns.append({"who": part["who"], "start": round(t, 3), "end": round(t + part["seconds"] / tempo, 3)})
            if part["who"]:
                speakers.append(part["who"])
                start = t * 25
                for j, v in enumerate(envelope(Path(part["path"]))):
                    idx = int(start + j / tempo)
                    if idx < len(env):
                        env[idx] = max(env[idx], v)
            t += part["seconds"] / tempo + GAP
        mix = "".join(f"[a{i}]" for i in range(len(parts)))
        filters.append(f"{mix}amix=inputs={len(parts)}:normalize=0,apad,atrim=0:{dur:.3f}[v]")
        _ff(*inputs, "-filter_complex", ";".join(filters), "-map", "[v]", "-ar", str(RATE), "-ac", "1", str(voice_track))
    else:
        _silence(voice_track, dur)
    tone = MOOD_TONE.get(scene.get("lighting", "day"), 110.0)
    bed = work / "bed.wav"
    if cues is not None:
        score.effects_track(cues, dur, bed)
    else:
        _ff("-f", "lavfi", "-i", f"anoisesrc=color=brown:amplitude=0.25:r={RATE}:d={dur:.3f}",
            "-f", "lavfi", "-i", f"sine=f={tone}:r={RATE}:d={dur:.3f}",
            "-filter_complex", "[0]lowpass=f=700,volume=0.35[n];[1]volume=0.05,tremolo=f=0.3:d=0.6[s];"
            "[n][s]amix=inputs=2:normalize=0,afade=t=in:d=0.6,afade=t=out:st=" + f"{max(0.0, dur - 0.6):.3f}:d=0.6[b]",
            "-map", "[b]", "-ac", "1", str(bed))
    final = work / "scene.wav"
    _ff("-i", str(voice_track), "-i", str(bed), "-filter_complex",
        f"[1]volume={0.8 if cues is not None else float(scene.get("bed", 0.5))}[b];[0][b]amix=inputs=2:normalize=0,alimiter=limit=0.95[m]",
        "-map", "[m]", "-t", f"{dur:.3f}", "-ar", str(RATE), "-ac", "1", str(final))
    return {"path": str(final), "voice_backend": lines.get("voice_backend"), "tempo": round(tempo, 3),
            "speech_seconds": round(speech_len / tempo, 2), "envelope": env, "speakers": speakers, "turns": turns,
            "fits": speech_len / tempo <= budget + 0.05}
