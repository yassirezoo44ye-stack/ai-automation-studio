"""Original music and sound effects, made from scratch by Flow (no samples, no licences).

Effects are short synthesized sounds placed on the action editor's cues. Music
is drums, a low pulse and strings in D minor whose strength follows the film.
"""
from __future__ import annotations

import wave
from pathlib import Path
from typing import Any

import numpy as np

RATE = 48000
BPM = 140
_BAR = 4 * 60 / BPM


def _t(seconds: float) -> np.ndarray:
    return np.arange(int(RATE * seconds), dtype=np.float32) / RATE


def _noise(n: int, seed: int) -> np.ndarray:
    return np.random.default_rng(seed).standard_normal(n).astype(np.float32)


def _smooth(x: np.ndarray, width: int) -> np.ndarray:
    """A moving average: a cheap low-pass filter."""
    c = np.cumsum(np.concatenate([np.zeros(width, np.float32), x]), dtype=np.float64)
    return ((c[width:] - c[:-width]) / width).astype(np.float32)


def _drop(start: float, end: float, speed: float, t: np.ndarray) -> np.ndarray:
    """A tone that falls from ``start`` to ``end`` Hz."""
    return np.sin(2 * np.pi * (end * t + (start - end) / speed * (1 - np.exp(-speed * t))))


def effect(name: str, seed: int = 0) -> np.ndarray:
    if name == "whoosh":
        t = _t(0.38)
        n = _noise(len(t), seed)
        body = _smooth(n, 14) - _smooth(n, 160)
        return body * np.sin(np.pi * np.clip(t / 0.38, 0, 1)) ** 3 * 1.5
    if name == "impact":
        t = _t(0.7)
        crack = _smooth(_noise(len(t), seed), 5) * np.exp(-t * 32) * 1.6
        return _drop(190, 42, 24, t) * np.exp(-t * 7) * 0.95 + crack
    if name == "clash":
        t = _t(0.9)
        ring = sum(np.sin(2 * np.pi * f * t) * np.exp(-t * d) for f, d in
                   ((1870, 7), (2790, 9), (4130, 13), (5320, 17), (3480, 8)))
        return ring * 0.13 + _noise(len(t), seed) * np.exp(-t * 60) * 0.5 + _drop(150, 50, 24, t) * np.exp(-t * 9) * 0.5
    if name == "explosion":
        t = _t(2.4)
        rumble = _smooth(_noise(len(t), seed), 90) * np.exp(-t * 1.9) * 9
        blast = _smooth(_noise(len(t), seed + 1), 8) * np.exp(-t * 9) * 1.5
        return np.tanh(_drop(120, 28, 6, t) * np.exp(-t * 2.2) * 1.2 + rumble + blast)
    if name == "riser":
        t = _t(1.8)
        n = _noise(len(t), seed)
        k = t / 1.8
        return (n - _smooth(n, 20)) * k ** 3 * 0.35 + np.sin(2 * np.pi * (180 * t + 170 * t ** 2)) * k ** 2 * 0.16
    raise KeyError(name)


def write_wav(path: Path, x: np.ndarray) -> None:
    with wave.open(str(path), "wb") as w:
        w.setparams((1, 2, RATE, 0, "NONE", ""))
        w.writeframes((np.clip(x, -1, 1) * 32000).astype("<i2").tobytes())


def effects_track(cues: list[tuple[float, str]], seconds: float, path: Path) -> None:
    """All of a scene's effects on one track, over a quiet wind-and-fire bed."""
    n = int(RATE * seconds)
    out = _smooth(_noise(n, 5), 260) * 0.5
    crackle = _noise(n, 6)
    crackle[np.abs(crackle) < 3.9] = 0
    out += _smooth(crackle, 9) * 0.5
    for i, (at, name) in enumerate(cues):
        sound = effect(name, i)
        a = int(at * RATE)
        b = min(n, a + len(sound))
        if a < n:
            out[a:b] += sound[: b - a] * 0.62
    write_wav(path, np.tanh(out))


def _place(bar: np.ndarray, sound: np.ndarray, at: float, gain: float) -> None:
    a = int(at * RATE)
    b = min(len(bar), a + len(sound))
    bar[a:b] += sound[: b - a] * gain


def _bar(index: int, force: float) -> np.ndarray:
    """One bar of music. ``force`` 0..1 adds layers: strings, pulse, drums, fast drums."""
    t = _t(_BAR)
    beat = 60 / BPM
    root = (36.71, 29.14, 32.70, 27.50)[(index // 2) % 4]     # D, Bb, C, A
    minor = root in (36.71, 27.50)
    out = np.zeros(len(t), np.float32)
    fade = np.minimum(1, np.minimum(t, _BAR - t) / 0.08)
    for ratio in (4, 4 * (1.1892 if minor else 1.2599), 6, 8):
        for detune in (0.997, 1.004):
            phase = root * ratio * detune * t
            out += (2 * (phase % 1) - 1) * (0.022 + 0.022 * force) * fade
    out = _smooth(out, 22)
    if force > 0.25:
        for step in range(8):
            d = _t(beat / 2)
            saw = _smooth(2 * ((root * 2 * d) % 1) - 1, 40)
            _place(out, saw * np.exp(-d * 9), step * beat / 2, 0.34 * force)
    if force > 0.4:
        hits = (0, 1.5, 2, 3, 3.5) if force > 0.7 else (0, 1.5, 3)
        for k, h in enumerate(hits):
            d = _t(0.5)
            drum = _drop(130, 52, 26, d) * np.exp(-d * 9) + _smooth(_noise(len(d), k), 12) * np.exp(-d * 40) * 0.7
            _place(out, drum, h * beat, 0.62 * force)
    if force > 0.7:
        for step in range(16):
            d = _t(0.06)
            n = _noise(len(d), step)
            _place(out, (n - _smooth(n, 8)) * np.exp(-d * 80), step * beat / 4, 0.09 if step % 4 else 0.16)
    return out


FORCE = {"setup": 0.2, "inciting": 0.5, "rising": 0.8, "climax": 1.0, "resolution": 0.12}


def music(scenes: list[dict[str, Any]], starts: list[float], seconds: float, path: Path) -> None:
    """Write the film's music bar by bar, so its length costs no memory."""
    total = int(RATE * seconds)
    done, index = 0, 0
    with wave.open(str(path), "wb") as w:
        w.setparams((1, 2, RATE, 0, "NONE", ""))
        while done < total:
            now = done / RATE + 0.3
            scene = max((i for i, s in enumerate(starts) if s <= now), default=0)
            bar = np.tanh(_bar(index, FORCE.get(scenes[scene].get("beat", ""), 0.5)))[: total - done]
            left = seconds - (done + np.arange(len(bar), dtype=np.float32)) / RATE
            bar = bar * np.clip(left / 2.5, 0, 1)
            w.writeframes((bar * 30000).astype("<i2").tobytes())
            done += len(bar)
            index += 1
