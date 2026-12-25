"""A small original background tune, synthesised here: no samples, no licences."""
from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

RATE = 48000
# A natural-minor scale from A2; four gentle bars that loop with small changes.
SCALE = (110.0, 123.47, 130.81, 146.83, 164.81, 174.61, 196.0)
BARS = ((0, 2, 4), (5, 0, 2), (2, 4, 6), (4, 6, 1))
BEAT = 0.62


def _note(degree: int) -> float:
    return SCALE[degree % 7] * 2 ** (degree // 7)


def _pluck(freq: float, seconds: float) -> np.ndarray:
    t = np.arange(int(seconds * RATE)) / RATE
    tone = sum(np.sin(2 * np.pi * freq * k * t) * np.exp(-t * (2.2 + 1.7 * k)) / k ** 1.4 for k in range(1, 6))
    return (tone * np.minimum(1.0, t / 0.006)).astype(np.float32)


def compose(seconds: float, out: Path, *, seed: int = 1) -> Path:
    rng = np.random.default_rng(seed)
    track = np.zeros(int((seconds + 4) * RATE), dtype=np.float32)

    def put(at: float, freq: float, length: float, gain: float) -> None:
        i = int(at * RATE)
        sound = _pluck(freq, length)[:max(0, len(track) - i)] * gain
        track[i:i + len(sound)] += sound

    t, bar = 0.0, 0
    while t < seconds:
        chord = BARS[bar % 4]
        put(t, _note(chord[0]) / 2, 2.6, 0.5)
        for k in range(8):
            put(t + k * BEAT / 2, _note(chord[(0, 1, 2, 1)[k % 4]] + 7), 1.4, 0.20 if k % 2 else 0.26)
        for k in range(4):              # the melody rests often, so speech has room
            if rng.random() < 0.55:
                put(t + k * BEAT, _note(chord[int(rng.integers(3))] + 14), 1.8, 0.24)
        t += 4 * BEAT
        bar += 1
    track = track[:int(seconds * RATE)]
    delay = int(0.27 * RATE)            # a little room around the notes
    track[delay:] += track[:-delay] * 0.22
    track *= 0.16 / max(1e-6, float(np.abs(track).max()))
    fade = min(len(track), int(2.0 * RATE))
    track[-fade:] *= np.linspace(1, 0, fade, dtype=np.float32)
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes((track * 32767).astype("<i2").tobytes())
    return out
