"""What makes Flow's drawn characters move like living ones.

A ``Pose`` is one instant of a body; the painters draw it. The ``Director``
decides every character's pose frame by frame: who walks in, who is looked at,
who gestures, breathes, blinks, jumps or pushes. Everything is eased from the
frame before, so nobody jumps from one drawing to another.
"""
from __future__ import annotations

import math
import random
import re
from dataclasses import dataclass


@dataclass
class Pose:
    mouth: float = 0.0      # 0 closed .. 1 wide open
    blink: bool = False
    left: float = 0.0       # arms: 0 hanging .. 1 raised
    right: float = 0.0
    look: float = 0.0       # head turned: -1 left .. 1 right
    nod: float = 0.0        # head down (+) or up (-)
    gait: float = 0.0       # 0 standing .. 1 full stride
    phase: float = 0.0      # where in the stride, radians
    breath: float = 0.0     # -1 out .. 1 in
    tail: float = 0.0       # -1 .. 1
    ear: float = 0.0        # 0 .. 1 twitch


@dataclass
class Placed:
    """Where a pose goes in the picture; distances are fractions of the frame height."""
    pose: Pose
    dx: float = 0.0
    lift: float = 0.0
    scale: float = 1.0
    lean: float = 0.0


ACTIONS = (
    ("push", r"يدفع|تدفع|يدفعان|push"),
    ("run", r"يركض|تركض|يجري نحو|تجري نحو|\brun"),
    ("asleep", r"نائم|asleep|sleepwalk"),
    ("walk", r"يمشي|تمشي|يمشيان|يسير|تسير|\bwalk"),
    ("joy", r"يحتفل|تحتفل|يرقص|ترقص|يضحكون|يقفز|تقفز|celebrat|danc|\bjump"),
    ("sing", r"يغني|تغني|\bsing"),
)


def action_of(scene: dict) -> str:
    text = str(scene.get("description") or "")
    return next((name for name, words in ACTIONS if re.search(words, text, re.I)), "")


def _ease(now: float, goal: float, dt: float, speed: float) -> float:
    return now + (goal - now) * min(1.0, dt * speed)


class Director:
    """Poses for a whole scene. ``places`` are the characters' x positions, 0..1 of the width."""

    def __init__(self, ids: list[str], places: list[float], *, duration: float, seed: int, aspect: float,
                 turns: list[tuple[str, float, float]], envelope: list[float], action: str = "", close: bool = False):
        self.ids, self.places, self.duration, self.aspect = ids, places, duration, aspect
        self.turns = sorted((t for t in turns if t[0] in ids), key=lambda t: t[1])
        self.envelope, self.action = envelope, action
        n = len(ids)
        rnd = random.Random(seed)
        self.tempo = [rnd.uniform(0.85, 1.15) for _ in ids]
        self.shift = [rnd.uniform(0, 6.28) for _ in ids]
        self.seed = seed
        self.x = [0.0] * n
        self.state = [Placed(Pose()) for _ in ids]
        self.entering: int | None = None
        first = {c: next((a for who, a, _ in self.turns if who == c), duration) for c in ids}
        if action == "walk" and n == 1:
            self.x[0] = -0.3 * aspect
        elif not close and duration >= 4 and (action == "run" or (n > 1 and seed % 3)):
            # Someone arrives: the one who speaks last, from the nearer side.
            k = max(range(n), key=lambda i: (first[ids[i]], -i))
            if first[ids[k]] > 1.5:
                self.entering = k
                self.x[k] = (-(places[k] + 0.18) if places[k] < 0.5 else 1.18 - places[k]) * aspect
        self.start = list(self.x)

    def _speaker(self, sec: float) -> int | None:
        return next((self.ids.index(who) for who, a, b in self.turns if a <= sec < b), None)

    def _addressed(self, k: int, sec: float) -> int | None:
        """Whom the speaker talks to: the one before, else the one after, else a neighbour."""
        others = [t for t in self.turns if t[0] != self.ids[k]]
        near = min(others, key=lambda t: abs(t[1] - sec), default=None)
        if near:
            return self.ids.index(near[0])
        return (k + 1) % len(self.ids) if len(self.ids) > 1 else None

    def _goal(self, k: int, sec: float, speaker: int | None) -> float:
        if self.action == "walk" and len(self.ids) == 1:
            return self.start[0] + 0.6 * self.aspect * sec / max(self.duration, 1)
        if self.action == "push":
            return 0.012 * math.sin(sec * 2.4)
        if speaker == k:
            other = self._addressed(k, sec)
            return 0.0 if other is None else math.copysign(0.05, self.places[other] - self.places[k])
        # Everyone shifts their feet now and then, each in their own time.
        step = int(sec / (3.2 * self.tempo[k]) + self.shift[k])
        return random.Random(self.seed * 31 + k * 7 + step).choice((-0.05, 0.0, 0.0, 0.05))

    def frame(self, sec: float, dt: float) -> list[Placed]:
        speaker = self._speaker(sec)
        out = []
        for k, was in enumerate(self.state):
            p, tempo, shift = was.pose, self.tempo[k], self.shift[k]
            speaking = speaker == k
            # ── feet
            arriving = self.entering == k and abs(self.x[k]) > 0.06
            top = 0.75 if self.action == "run" else 0.5 if arriving else 0.3 if self.action == "walk" else 0.13
            gap = self._goal(k, sec, speaker) - self.x[k]
            move = max(-top * dt, min(top * dt, gap * min(1.0, dt * 5)))
            self.x[k] += move
            speed = abs(move) / dt if dt else 0.0
            gait = _ease(p.gait, min(1.0, speed / 0.2) if speed > 0.012 else 0.0, dt, 9)
            if self.action == "push":
                gait = 0.55
            phase = p.phase + dt * (5.0 + 14.0 * min(speed, 0.6)) * (1 if gait > 0.02 else 0)
            # ── eyes and head: look at whoever speaks, look where you walk
            if speed > 0.06:
                look = math.copysign(0.9, move)
            elif speaking:
                other = self._addressed(k, sec)
                look = 0.0 if other is None else math.copysign(0.75, self.places[other] - self.places[k])
                look *= 1.0 if math.sin(sec * 0.9 + shift) > -0.5 else 0.15      # a glance at the audience
            elif speaker is not None:
                look = math.copysign(0.85, self.places[speaker] - self.places[k])
            else:
                look = random.Random(self.seed + k * 13 + int(sec / 1.7 + shift)).choice((-0.7, -0.3, 0.0, 0.4, 0.7))
            if self.action == "push":
                look = 0.9
            # ── voice, arms
            mouth = 0.0
            if speaking and self.envelope:
                loud = self.envelope[min(len(self.envelope) - 1, int(sec * 25))]
                if loud > 0.12:
                    mouth = min(1.0, loud * 1.4) * (0.4 + 0.6 * abs(math.sin(sec * 11 + shift)))
            left = right = 0.06 + 0.04 * math.sin(sec * 1.3 + shift)
            if speaking:
                right = 0.38 + 0.3 * math.sin(sec * 3.1 * tempo + shift)
                left = 0.2 + 0.24 * math.sin(sec * 2.2 * tempo + shift * 2)
            if gait > 0.05:
                left += 0.2 * gait * math.sin(phase)
                right -= 0.2 * gait * math.sin(phase)
            lift = nod = lean = 0.0
            if self.action == "push":
                left, right, lean = 0.5, 0.55, 0.16 + 0.05 * math.sin(sec * 2.4)
            elif self.action == "asleep":
                left = right = 0.52
            elif self.action == "sing" and speaking:
                left, right = 0.75 + 0.15 * math.sin(sec * 2.1), 0.75 + 0.15 * math.cos(sec * 2.1)
                lean, nod = 0.07 * math.sin(sec * 2.1), -0.12
            elif self.action == "joy":
                left = right = 0.7 + 0.25 * math.sin(sec * 6 * tempo + shift)
                lift = 0.045 * abs(math.sin(sec * 4.2 * tempo + shift))
            for who, a, b in self.turns:
                if self.ids[k] == who:
                    lift += 0.022 * math.sin(math.pi * (sec - a) / 0.35) if a <= sec < a + 0.35 else 0.0
                elif b - 0.1 <= sec < b + 0.6:                   # the others nod at the end of a line
                    nod += 0.14 * math.sin(math.pi * (sec - b + 0.1) / 0.35) ** 2
            if speaking:
                nod += 0.07 * math.sin(sec * 5.3 + shift)
                lean += 0.035 * math.sin(sec * 1.9 + shift)
            lift += 0.008 * gait * abs(math.sin(phase))
            pose = Pose(
                mouth=mouth, blink=self.action == "asleep" or (sec + shift) % (3.1 + 0.5 * k) < 0.14,
                left=_ease(p.left, left, dt, 8), right=_ease(p.right, right, dt, 8),
                look=_ease(p.look, look, dt, 6), nod=_ease(p.nod, nod, dt, 14), gait=gait, phase=phase,
                breath=math.sin(sec * 1.9 * tempo + shift),
                tail=math.sin(sec * (6.5 if speaking or self.action == "joy" else 2.4) * tempo + shift),
                ear=max(0.0, math.sin((sec + shift) * 1.7)) ** 24,
            )
            placed = Placed(pose, self.x[k], lift, _ease(was.scale, 1.07 if speaking and len(self.ids) > 1 else 1.0, dt, 4),
                            _ease(was.lean, lean, dt, 8))
            self.state[k] = placed
            out.append(placed)
        return out
