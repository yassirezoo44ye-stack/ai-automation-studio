"""Voice fingerprints: one fixed, recognisable voice per character.

A fingerprint is a synthetic eSpeak NG voice with a set pitch and speed, written
as ``ar+f3:p45:s160``. It is stored on the character, so every scene and episode
sounds the same. None of them imitates a real person.
"""
from __future__ import annotations

import re
from typing import Any

# Pitches measured on one Arabic sentence; neighbours in a group are about 20% apart.
PRESETS: dict[str, str] = {
    "woman-1": "ar+f3:p45:s160",
    "woman-2": "ar+f2:p25:s150",
    "woman-3": "ar+f5:p70:s170",
    "man-1": "ar+m3:p50:s162",
    "man-2": "ar+m7:p15:s148",
    "man-3": "ar+m4:p85:s170",
    "girl": "ar+f2:p99:s170",
    "boy": "ar+f4:p75:s176",
    "elder-woman": "ar+f1:p20:s136",
    "elder-man": "ar+m8:p35:s136",
    "robot": "ar+m5:p5:s150",
}
_GROUPS = {
    ("female", "adult"): ("woman-1", "woman-2", "woman-3"),
    ("male", "adult"): ("man-1", "man-2", "man-3"),
    ("female", "child"): ("girl",),
    ("male", "child"): ("boy",),
    ("female", "elder"): ("elder-woman", "woman-2"),
    ("male", "elder"): ("elder-man", "man-2"),
}
_VOICE = re.compile(r"(?:ar|en)?(?:\+([a-z]{1,8}[0-9]?))?(?::p([0-9]{1,2}))?(?::s([0-9]{2,3}))?")

_ROBOT = re.compile(r"robot|android|machine|روبوت|آلي", re.I)
_FEMALE = re.compile(r"\b(?:woman|girl|female|lady|mother|grandmother|she|her)\b|امرأة|إمرأة|فتاة|بنت|سيدة|طفلة|أنثى|والدة|جدة|عجوزة|شابة", re.I)
_MALE = re.compile(r"\b(?:man|boy|male|father|grandfather|he|his)\b|رجل|شاب(?!ة)|ولد|فتى|طفل(?!ة)|ذكر|والد(?!ة)", re.I)
_CHILD = re.compile(r"\b(?:child|kid|boy|girl)\b|طفل|صبي|ولد صغير|بنت صغيرة", re.I)
_ELDER = re.compile(r"\b(?:elderly|old (?:man|woman)|grand(?:mother|father))\b|عجوز|مسن|جدة|شيخ كبير|السبعين|الثمانين", re.I)


def parse(voice: str) -> tuple[str, int, int]:
    """(variant, pitch 0-99, words per minute). Anything unexpected is the plain voice."""
    m = _VOICE.fullmatch(str(voice or ""))
    if not m:
        return "", 50, 165
    variant, pitch, speed = m.groups()
    return variant or "", int(pitch or 50), max(80, min(int(speed or 165), 260))


def _group(raw: dict[str, Any]) -> tuple[str, str] | None:
    looks = f"{raw.get('appearance') or ''} {raw.get('role') or ''}"
    gender = str(raw.get("gender") or "").lower()
    if gender not in ("male", "female"):
        gender = "female" if _FEMALE.search(looks) else "male" if _MALE.search(looks) else ""
    age = str(raw.get("age") or "").lower()
    if age not in ("child", "adult", "elder"):
        age = "child" if _CHILD.search(looks) else "elder" if _ELDER.search(looks) else "adult"
    return (gender, age) if gender else None


def choose(raw: dict[str, Any], taken: set[str]) -> str:
    """The best free voice for this character; a cast shares one only when it runs out."""
    if _ROBOT.search(f"{raw.get('appearance') or ''} {raw.get('role') or ''}"):
        names: tuple[str, ...] = ("robot",)
    else:
        group = _group(raw)
        if group:
            names = (*_GROUPS[group], *_GROUPS[(group[0], "adult")])
        else:
            names = ("man-1", "woman-1", "man-2", "woman-2", "man-3", "woman-3")
    for name in names:
        if PRESETS[name] not in taken:
            return PRESETS[name]
    return PRESETS[names[0]]


def assign(characters: list[dict[str, Any]], raw: list[dict[str, Any]]) -> None:
    """Give a voice to every character that came without one."""
    taken = {c["voice"] for c, r in zip(characters, raw) if r.get("voice")}
    for c, r in zip(characters, raw):
        if not r.get("voice"):
            c["voice"] = choose(r, taken)
            taken.add(c["voice"])
